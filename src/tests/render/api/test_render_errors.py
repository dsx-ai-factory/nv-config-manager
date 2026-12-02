# SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Manual render error responses through the real render pipeline."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from jinja2 import DictLoader
from nv_config_manager_dcim import (
    DeviceRenderData,
    LocationRenderData,
    RenderData,
    RenderDeviceIdentity,
    RenderFirmwareData,
    RenderLocation,
)
from nv_config_manager_templates.filters import FilterException, TemplateConfigurationException
from nv_config_manager_templates.render import Renderer

from nv_config_manager.dcim import (
    DCIMAuthenticationError,
    DCIMConnectivityError,
    DCIMInvalidDataError,
)
from nv_config_manager.render.api.main import app
from nv_config_manager.render.api.render_v1 import RenderErrorResponse
from nv_config_manager.render.dispatch import EventDispatcher
from nv_config_manager.render.producer import update_stale_renders

ENTRYPOINT = "cumulus-linux/leaf/test/entrypoint/startup.yaml.j2"


@pytest.fixture
def render_pipeline(monkeypatch):
    """Use real filters/templates with in-memory DCIM, storage, and lock boundaries."""
    monkeypatch.setenv("LOCAL_VENV", "1")
    location = RenderLocation(name="test-site", kind="Site")
    data = RenderData(
        device=DeviceRenderData(
            identity=RenderDeviceIdentity(
                id="device-1",
                name="switch-1",
                platform="Cumulus Linux",
                role="Leaf",
                model="test-model",
                location=location,
            ),
            firmware=RenderFirmwareData(desired_version="test"),
        ),
        location=LocationRenderData(location=location),
    )
    dcim = AsyncMock()
    dcim.get_render_device_status.return_value = SimpleNamespace(
        render_enabled=True, is_aggregate_managed=False
    )
    dcim.get_render_data.return_value = data

    @asynccontextmanager
    async def session():
        yield dcim

    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = DictLoader({ENTRYPOINT: "test configuration"})
    lock = AsyncMock()
    lock.acquire.return_value = True
    storage = AsyncMock()
    storage.__aenter__.return_value = storage
    storage_factory = Mock(return_value=storage)
    monkeypatch.setattr("nv_config_manager.render.render.dcim_client_session", session)
    monkeypatch.setattr("nv_config_manager.render.render.is_aggregate_environment", lambda: False)
    monkeypatch.setattr("nv_config_manager.render.render.Renderer", lambda: renderer)
    monkeypatch.setattr("nv_config_manager.render.render.config_store_client", storage_factory)
    monkeypatch.setattr(
        "nv_config_manager.render.api.render_v1.create_lock", AsyncMock(return_value=lock)
    )
    return SimpleNamespace(
        client=TestClient(app, raise_server_exceptions=False),
        renderer=renderer,
        dcim=dcim,
        lock=lock,
        storage=storage,
        storage_factory=storage_factory,
    )


@pytest.mark.parametrize(
    "template,missing",
    [
        (
            '{{ location_data|site_aggregates("Loopback") }}',
            "Found no aggregates in role 'Loopback'",
        ),
        ("{{ device_data|ztp_servers }}", "device.services.ztp"),
    ],
)
def test_template_input_failure_returns_422_without_persisting(
    render_pipeline, template, missing, caplog
):
    """The two reported errors retain their reason through Jinja, execution, and HTTP."""
    pipeline = render_pipeline
    pipeline.renderer.environment.loader = DictLoader({ENTRYPOINT: template})
    response = pipeline.client.post("/v1/render/device-1/render")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "device-1" in detail
    assert missing in detail
    assert RenderErrorResponse.model_validate(response.json()).detail == detail
    pipeline.storage_factory.assert_not_called()
    pipeline.lock.release.assert_awaited_once()
    input_logs = [
        record
        for record in caplog.records
        if record.exc_info and isinstance(record.exc_info[1], FilterException)
    ]
    assert len(input_logs) == 1
    assert input_logs[0].name == "nv_config_manager.render.api.render_v1"


@pytest.mark.parametrize(
    "failure",
    [
        DCIMConnectivityError("private backend details"),
        DCIMAuthenticationError("private token details"),
        DCIMInvalidDataError("private provider details"),
        TimeoutError("private timeout details"),
    ],
)
def test_provider_failures_remain_generic_500(render_pipeline, failure):
    """Input-response handling must not reclassify dependency failures or leak details."""
    pipeline = render_pipeline
    pipeline.dcim.get_render_data.side_effect = failure
    response = pipeline.client.post("/v1/render/device-1/render")
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    pipeline.storage_factory.assert_not_called()
    pipeline.lock.release.assert_awaited_once()


@pytest.mark.parametrize(
    "failure",
    [
        ValueError("private runtime details"),
        TemplateConfigurationException("private config details"),
    ],
)
def test_other_render_failures_remain_500(render_pipeline, monkeypatch, failure):
    """Only FilterException is an input error; generic validation errors are insufficient."""
    pipeline = render_pipeline
    monkeypatch.setattr(pipeline.renderer, "render_entrypoints", Mock(side_effect=failure))
    response = pipeline.client.post("/v1/render/device-1/render")
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    pipeline.storage_factory.assert_not_called()
    pipeline.lock.release.assert_awaited_once()


def test_template_syntax_failure_remains_500(render_pipeline):
    """A broken template is not classified as bad DCIM input."""
    pipeline = render_pipeline
    pipeline.renderer.environment.loader = DictLoader({ENTRYPOINT: "{% if %}"})
    response = pipeline.client.post("/v1/render/device-1/render")
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    pipeline.lock.release.assert_awaited_once()


def test_persistence_failure_remains_500(render_pipeline):
    """Storage failures retain server status and always release the render lock."""
    pipeline = render_pipeline
    pipeline.storage.persist_files.side_effect = RuntimeError("private storage details")
    response = pipeline.client.post("/v1/render/device-1/render")
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    pipeline.storage.persist_files.assert_awaited_once()
    pipeline.lock.release.assert_awaited_once()


def test_manual_render_lock_contention_remains_409(render_pipeline):
    pipeline = render_pipeline
    pipeline.lock.acquire.return_value = False
    response = pipeline.client.post("/v1/render/device-1/render")
    assert response.status_code == 409
    pipeline.dcim.get_render_data.assert_not_awaited()
    pipeline.lock.release.assert_not_awaited()


def test_request_body_validation_still_returns_error_list(render_pipeline):
    pipeline = render_pipeline
    response = pipeline.client.post("/v1/render/device-1/render", json={"commit_message": []})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    RenderErrorResponse.model_validate(response.json())
    pipeline.lock.acquire.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["dispatcher", "updater"])
async def test_background_render_input_is_logged_once_at_entry_boundary(
    render_pipeline,
    monkeypatch,
    caplog,
    entrypoint,
):
    """Real renderer failures produce one diagnostic through each background entrypoint."""
    pipeline = render_pipeline
    pipeline.renderer.environment.loader = DictLoader({ENTRYPOINT: "{{ device_data|ztp_servers }}"})
    if entrypoint == "dispatcher":
        provider = SimpleNamespace(register_render_event_handlers=lambda registry: None)
        dispatcher = EventDispatcher(provider)
        await dispatcher.nautobot_change_dispatch(
            {
                "device_id": "device-1",
                "user": "test",
                "commit_message": "test render",
            }
        )
        expected_logger = "nv_config_manager.render.dispatch"
    else:
        monkeypatch.setattr(
            "nv_config_manager.render.producer.load_stale_renders",
            AsyncMock(return_value=["device-1"]),
        )
        monkeypatch.setattr(
            "nv_config_manager.render.producer.create_lock", AsyncMock(return_value=pipeline.lock)
        )
        assert (
            await update_stale_renders(
                desired_version="engine=nv-config-manager-templates:1.0.0;plugins=none"
            )
            == 0
        )
        expected_logger = "nv_config_manager.render.producer"

    error_logs = [record for record in caplog.records if record.levelname == "ERROR"]
    assert len(error_logs) == 1
    assert error_logs[0].name == expected_logger
    assert error_logs[0].exc_info is not None
    assert isinstance(error_logs[0].exc_info[1], FilterException)
    pipeline.storage_factory.assert_not_called()
