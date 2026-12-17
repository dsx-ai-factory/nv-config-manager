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
"""Test Cumulus Hardware Validation Workflow."""

import base64
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest
from nv_config_manager_dcim.workflow_models import Platform
from temporalio import activity
from temporalio.client import Client, WorkflowHandle
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from nv_config_manager_workflows.activities.dcim import (
    GetNetworkDeviceInput,
    GetNetworkDeviceOutput,
    GetNetworkDevicesInput,
    GetNetworkDevicesOutput,
)
from nv_config_manager_workflows.activities.hardware_validation import (
    CreateConsolidatedExcelInput,
    CreateConsolidatedExcelOutput,
    CreateExcelInput,
    CreateExcelOutput,
    HardwareValidationInput,
    HardwareValidationOutput,
    HardwareValidationResult,
    NetworkDeviceData,
)
from nv_config_manager_workflows.activities.nats import PublishNatsInput
from nv_config_manager_workflows.workflows.cumulus_hardware_validation import (
    ARISTA_EOS_PATCH_ID,
    PER_DEVICE_FAILURES_PATCH_ID,
    SUPPORTED_PLATFORMS,
    ValidateHardwareInput,
    ValidateHardwareWorkflow,
)

from .hardware_validation_data import (
    PLATFORM_RESPONSE,
    TEST_DEVICE,
)

TEST_RETRY_POLICY = RetryPolicy(maximum_attempts=1)
TEST_TIMEOUT = timedelta(seconds=10)


@activity.defn(name="get_network_devices")
async def mock_get_network_devices(
    activity_input: GetNetworkDevicesInput,
) -> GetNetworkDevicesOutput:
    """Mock get_network_devices activity."""
    device = TEST_DEVICE.model_copy()
    device.platform = Platform.CUMULUS_LINUX  # Ensure it's detected as Cumulus
    return GetNetworkDevicesOutput(devices=[device])


@activity.defn(name="get_network_device")
async def mock_get_network_device(
    activity_input: GetNetworkDeviceInput,
) -> GetNetworkDeviceOutput:
    """Mock get_network_device activity."""
    device = TEST_DEVICE.model_copy()
    device.id = activity_input.device_id
    return GetNetworkDeviceOutput(device=device)


@activity.defn(name="get_platform")
def mock_get_platform(
    _activity_input: HardwareValidationInput,
) -> HardwareValidationOutput:
    """Mock get_platform activity with real switch data."""
    return HardwareValidationOutput(info=PLATFORM_RESPONSE)


@activity.defn(name="publish_nats")
async def mock_publish_nats(_activity_input: PublishNatsInput) -> None:
    """Mock publish nats activity."""
    return None


@activity.defn(name="get_platform_environment_fan")
def mock_get_platform_environment_fan(
    _activity_input: HardwareValidationInput,
) -> HardwareValidationOutput:
    """Mock get_platform_environment_fan activity."""
    return HardwareValidationOutput(info={"mock": "fan_data"})


@activity.defn(name="get_platform_environment_led")
def mock_get_platform_environment_led(
    _activity_input: HardwareValidationInput,
) -> HardwareValidationOutput:
    """Mock get_platform_environment_led activity."""
    return HardwareValidationOutput(info={"mock": "led_data"})


@activity.defn(name="get_platform_environment_psu")
def mock_get_platform_environment_psu(
    _activity_input: HardwareValidationInput,
) -> HardwareValidationOutput:
    """Mock get_platform_environment_psu activity."""
    return HardwareValidationOutput(info={"mock": "psu_data"})


@activity.defn(name="get_platform_environment_voltage")
def mock_get_platform_environment_voltage(
    _activity_input: HardwareValidationInput,
) -> HardwareValidationOutput:
    """Mock get_platform_environment_voltage activity."""
    return HardwareValidationOutput(info={"mock": "voltage_data"})


@activity.defn(name="get_platform_inventory")
def mock_get_platform_inventory(
    _activity_input: HardwareValidationInput,
) -> HardwareValidationOutput:
    """Mock get_platform_inventory activity."""
    return HardwareValidationOutput(info={"mock": "inventory_data"})


@activity.defn(name="create_excel_export")
def mock_create_excel_export(
    _activity_input: CreateExcelInput,
) -> CreateExcelOutput:
    """Mock create_excel_export activity."""
    # Create a minimal Excel file in memory for testing
    # Create a simple DataFrame for the mock
    df = pd.DataFrame(
        [
            {
                "device_name": "test-device",
                "rack_name": "test-rack",
                "rack_position": "1",
                "item_name": "test-item",
                "status": "ok",
            }
        ]
    )

    excel_buffer = BytesIO()
    df.to_excel(excel_buffer, index=False, engine="openpyxl")
    excel_buffer.seek(0)
    mock_excel_data = excel_buffer.getvalue()

    # Base64 encode for Temporal serialization
    excel_data_b64 = base64.b64encode(mock_excel_data).decode("utf-8")

    return CreateExcelOutput(excel_data=excel_data_b64, row_count=len(df))


@activity.defn(name="create_consolidated_excel_export")
async def mock_create_consolidated_excel_export(
    activity_input: CreateConsolidatedExcelInput,
) -> CreateConsolidatedExcelOutput:
    """Mock create_consolidated_excel_export activity."""
    excel_buffer = BytesIO()
    worksheet_counts = {}
    total_row_count = 0

    with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
        # Create a simple worksheet for each stage
        for stage_name in activity_input.stage_data.keys():
            df = pd.DataFrame(
                [
                    {
                        "device_name": "test-device",
                        "rack_name": "test-rack",
                        "rack_position": "42",
                        "item_name": f"test-{stage_name}",
                        "status": "ok",
                    }
                ]
            )
            sheet_name = stage_name.capitalize()
            df.to_excel(writer, sheet_name=sheet_name, index=False)
            worksheet_counts[sheet_name] = 1
            total_row_count += 1

    excel_buffer.seek(0)
    mock_excel_data = excel_buffer.getvalue()
    excel_data_b64 = base64.b64encode(mock_excel_data).decode("utf-8")

    return CreateConsolidatedExcelOutput(
        excel_data=excel_data_b64,
        total_row_count=total_row_count,
        worksheet_counts=worksheet_counts,
    )


@pytest.mark.asyncio
@patch("nv_config_manager_workflows.stage.mixin.workflow.time", return_value=float(0))
@patch(
    "nv_config_manager_workflows.workflows.cumulus_hardware_validation.DEFAULT_ACTIVITY_RETRY_POLICY",
    return_value=TEST_RETRY_POLICY,
)
@patch(
    "nv_config_manager_workflows.workflows.cumulus_hardware_validation.timedelta",
    return_value=TEST_TIMEOUT,
)
async def test_cumulus_hardware_validation_workflow(
    _mock_timedelta: Any,
    _mock_retry_policy: Any,
    _mock_time: Any,
    env: Any,
) -> None:
    """Test hardware validation workflow with real switch API data."""
    task_queue_name = str(uuid.uuid4())
    client: Client = env.client

    async with Worker(
        client,
        task_queue=task_queue_name,
        workflows=[ValidateHardwareWorkflow],
        activities=[
            mock_get_network_devices,
            mock_get_network_device,
            mock_get_platform,
            mock_publish_nats,
            mock_get_platform_environment_fan,
            mock_get_platform_environment_led,
            mock_get_platform_environment_psu,
            mock_get_platform_environment_voltage,
            mock_get_platform_inventory,
            mock_create_excel_export,
            mock_create_consolidated_excel_export,
        ],
        activity_executor=ThreadPoolExecutor(5),
    ):
        workflow_input = ValidateHardwareInput(
            site="test-site",
            roles=["tor-switch"],
            status=["active"],
            tenant="test-tenant",
            device_type_ids=[],
            raise_for_invalid=False,
        )
        workflow_id = str(uuid.uuid4())

        handle: WorkflowHandle = await client.start_workflow(
            ValidateHardwareWorkflow.run,
            workflow_input,
            id=workflow_id,
            task_queue=task_queue_name,
            run_timeout=timedelta(minutes=2),
        )

        result = await handle.result()
        assert isinstance(result, HardwareValidationResult)
        assert result.success is True

        stages = await handle.query("stages")
        assert len(stages) == 9

        completed_stages = [s for s in stages if s["state"] == "COMPLETE"]
        assert len(completed_stages) == 9

        stage_names = {s["name"] for s in stages}
        expected_stages = {
            "get_devices_to_validate",
            "get_device_info",
            "get_platform",
            "get_environment_fan",
            "get_environment_led",
            "get_environment_psu",
            "get_environment_voltage",
            "get_inventory",
            "generate_consolidated_report",
        }
        assert stage_names == expected_stages

        for stage in stages:
            stage_name = stage["name"]
            stage_output = stage.get("output", {})

            if stage_name == "get_device_info":
                assert "devices_data" in stage_output
                assert len(stage_output["devices_data"]) > 0

            elif stage_name == "get_platform":
                assert "devices_info" in stage_output
                display = stage_output.get("display", "")
                assert "validation completed" in display

            elif stage_name in [
                "get_environment_fan",
                "get_environment_led",
                "get_environment_psu",
                "get_environment_voltage",
                "get_inventory",
            ]:
                assert "devices_info" in stage_output
                display = stage_output.get("display", "")
                assert "Export to Excel" not in display
                assert "validation completed" in display

            elif stage_name == "generate_consolidated_report":
                display = stage_output.get("display", "")
                assert "Download Excel Summary" in display
                assert "total_row_count" in stage_output
                assert stage_output["total_row_count"] > 0


@activity.defn(name="get_network_devices")
async def mock_get_network_devices_empty(
    activity_input: GetNetworkDevicesInput,
) -> GetNetworkDevicesOutput:
    """Mock get_network_devices activity that returns no devices."""
    return GetNetworkDevicesOutput(devices=[])


@activity.defn(name="get_network_devices")
async def mock_get_network_devices_invalid_filter(
    _activity_input: GetNetworkDevicesInput,
) -> GetNetworkDevicesOutput:
    """Mock get_network_devices activity with a Nautobot GraphQL filter error."""
    raise ApplicationError(
        "GraphQL error: {'tenant': "
        "['Select a valid choice. invalid-tenant is not one of the available choices.']}",
        non_retryable=True,
    )


@activity.defn(name="create_consolidated_excel_export")
async def mock_create_consolidated_excel_export_empty(
    activity_input: CreateConsolidatedExcelInput,
) -> CreateConsolidatedExcelOutput:
    """Mock create_consolidated_excel_export activity for empty result."""
    excel_buffer = BytesIO()
    with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
        df = pd.DataFrame(columns=["message"])
        df.loc[0] = ["No devices matched the specified criteria"]
        df.to_excel(writer, sheet_name="Summary", index=False)

    excel_buffer.seek(0)
    mock_excel_data = excel_buffer.getvalue()
    excel_data_b64 = base64.b64encode(mock_excel_data).decode("utf-8")

    return CreateConsolidatedExcelOutput(
        excel_data=excel_data_b64, total_row_count=0, worksheet_counts={"Summary": 1}
    )


@pytest.mark.asyncio
@patch("nv_config_manager_workflows.stage.mixin.workflow.time", return_value=float(0))
@patch(
    "nv_config_manager_workflows.workflows.cumulus_hardware_validation.DEFAULT_ACTIVITY_RETRY_POLICY",
    return_value=TEST_RETRY_POLICY,
)
@patch(
    "nv_config_manager_workflows.workflows.cumulus_hardware_validation.timedelta",
    return_value=TEST_TIMEOUT,
)
async def test_cumulus_hardware_validation_workflow_no_devices(
    _mock_timedelta: Any,
    _mock_retry_policy: Any,
    _mock_time: Any,
    env: Any,
) -> None:
    """Test hardware validation workflow when no devices match the filter criteria."""
    task_queue_name = str(uuid.uuid4())
    client: Client = env.client

    async with Worker(
        client,
        task_queue=task_queue_name,
        workflows=[ValidateHardwareWorkflow],
        activities=[
            mock_get_network_devices_empty,
            mock_get_network_device,
            mock_get_platform,
            mock_publish_nats,
            mock_get_platform_environment_fan,
            mock_get_platform_environment_led,
            mock_get_platform_environment_psu,
            mock_get_platform_environment_voltage,
            mock_get_platform_inventory,
            mock_create_excel_export,
            mock_create_consolidated_excel_export_empty,
        ],
        activity_executor=ThreadPoolExecutor(5),
    ):
        workflow_input = ValidateHardwareInput(
            site="test-site",
            roles=["non-existent-role"],
            status=["active"],
            tenant="test-tenant",
            device_type_ids=[],
            raise_for_invalid=False,
        )
        workflow_id = str(uuid.uuid4())

        handle: WorkflowHandle = await client.start_workflow(
            ValidateHardwareWorkflow.run,
            workflow_input,
            id=workflow_id,
            task_queue=task_queue_name,
            run_timeout=timedelta(minutes=2),
        )

        result = await handle.result()
        assert isinstance(result, HardwareValidationResult)
        assert result.success is False
        assert result.devices_validated == 0
        assert result.total_entries == 0

        stages = await handle.query("stages")
        completed_stages = [s for s in stages if s["state"] == "COMPLETE"]
        unreachable_stages = [s for s in stages if s["state"] == "UNREACHABLE"]
        assert [stage["name"] for stage in completed_stages] == ["get_devices_to_validate"]
        assert len(unreachable_stages) == len(stages) - 1

        discovery_stage = next(s for s in stages if s["name"] == "get_devices_to_validate")
        assert "No devices matched the specified filters" in discovery_stage["output"]["display"]
        assert result.message == discovery_stage["output"]["display"]


@pytest.mark.asyncio
@patch("nv_config_manager_workflows.stage.mixin.workflow.time", return_value=float(0))
@patch(
    "nv_config_manager_workflows.workflows.cumulus_hardware_validation.DEFAULT_ACTIVITY_RETRY_POLICY",
    return_value=TEST_RETRY_POLICY,
)
@patch(
    "nv_config_manager_workflows.workflows.cumulus_hardware_validation.timedelta",
    return_value=TEST_TIMEOUT,
)
async def test_cumulus_hardware_validation_workflow_invalid_filter(
    _mock_timedelta: Any,
    _mock_retry_policy: Any,
    _mock_time: Any,
    env: Any,
) -> None:
    """Test hardware validation returns a clean result for invalid Nautobot filters."""
    task_queue_name = str(uuid.uuid4())
    client: Client = env.client

    async with Worker(
        client,
        task_queue=task_queue_name,
        workflows=[ValidateHardwareWorkflow],
        activities=[
            mock_get_network_devices_invalid_filter,
            mock_publish_nats,
        ],
    ):
        workflow_input = ValidateHardwareInput(
            site="test-site",
            roles=["tor-switch"],
            status=["active"],
            tenant="invalid-tenant",
            device_type_ids=[],
            raise_for_invalid=False,
        )
        workflow_id = str(uuid.uuid4())

        handle: WorkflowHandle = await client.start_workflow(
            ValidateHardwareWorkflow.run,
            workflow_input,
            id=workflow_id,
            task_queue=task_queue_name,
            run_timeout=timedelta(minutes=2),
        )

        result = await handle.result()
        assert isinstance(result, HardwareValidationResult)
        assert result.success is False
        assert result.devices_validated == 0
        assert result.total_entries == 0
        assert "Invalid hardware validation device filter" in result.message
        assert "tenant: Select a valid choice" in result.message
        assert "invalid-tenant is not one of the available choices" in result.message

        stages = await handle.query("stages")
        completed_stages = [s for s in stages if s["state"] == "COMPLETE"]
        unreachable_stages = [s for s in stages if s["state"] == "UNREACHABLE"]
        assert [stage["name"] for stage in completed_stages] == ["get_devices_to_validate"]
        assert len(unreachable_stages) == len(stages) - 1

        discovery_stage = next(s for s in stages if s["name"] == "get_devices_to_validate")
        assert discovery_stage["output"]["invalid_filter"] is True
        assert "tenant: Select a valid choice" in discovery_stage["output"]["display"]


# ---------------------------------------------------------------------------
# Platform selection and per-device failures, with the activities mocked out
# ---------------------------------------------------------------------------

_WORKFLOW_MODULE = "nv_config_manager_workflows.workflows.cumulus_hardware_validation"


def _device_on(platform: Platform, name: str) -> NetworkDeviceData:
    device = TEST_DEVICE.model_copy()
    device.id = f"{name}-id"
    device.name = name
    device.platform = platform
    return device


def _workflow_instance() -> ValidateHardwareWorkflow:
    with patch("nv_config_manager_workflows.stage.mixin.workflow.time", return_value=0.0):
        return ValidateHardwareWorkflow()


async def _devices_to_validate(
    execute_activity: AsyncMock, patched: MagicMock
) -> ValidateHardwareWorkflow.GetDevicesToValidateStageOutput:
    with (
        patch(f"{_WORKFLOW_MODULE}.workflow.execute_activity", new=execute_activity),
        patch(f"{_WORKFLOW_MODULE}.workflow.patched", new=patched),
    ):
        return cast(
            ValidateHardwareWorkflow.GetDevicesToValidateStageOutput,
            await cast(Any, ValidateHardwareWorkflow.get_devices_to_validate).__wrapped__(
                _workflow_instance(),
                ValidateHardwareWorkflow.GetDevicesToValidateStageInput(
                    site="site-1", roles=[], status=["Active"], tenant=None, device_type_ids=[]
                ),
            ),
        )


def _dcim_returning(*devices: NetworkDeviceData) -> AsyncMock:
    return AsyncMock(return_value=GetNetworkDevicesOutput(devices=list(devices)))


@pytest.mark.asyncio
async def test_devices_are_restricted_to_supported_platforms() -> None:
    """Arista EOS is validated like Cumulus Linux; other platforms are skipped."""
    execute_activity = _dcim_returning(
        _device_on(Platform.CUMULUS_LINUX, "leaf-1"),
        _device_on(Platform.ARISTA_EOS, "mgmt-leaf-1"),
        _device_on(Platform.JUNIPER_JUNOS, "border-1"),
    )
    patched = MagicMock(return_value=True)

    output = await _devices_to_validate(execute_activity, patched)

    patched.assert_called_once_with(ARISTA_EOS_PATCH_ID)
    assert [device.name for device in output.devices] == ["leaf-1", "mgmt-leaf-1"]
    assert output.display == "Found 2 Cumulus Linux and Arista EOS devices."
    # The DCIM is asked for the supported platforms only.
    [query] = [call.args[1] for call in execute_activity.await_args_list]
    assert query.platforms == SUPPORTED_PLATFORMS


@pytest.mark.asyncio
async def test_devices_recorded_before_the_patch_stay_cumulus_only() -> None:
    """A history from before Arista EOS support replays with its Cumulus-only selection."""
    execute_activity = _dcim_returning(
        _device_on(Platform.CUMULUS_LINUX, "leaf-1"),
        _device_on(Platform.ARISTA_EOS, "mgmt-leaf-1"),
    )

    output = await _devices_to_validate(execute_activity, MagicMock(return_value=False))

    assert [device.name for device in output.devices] == ["leaf-1"]
    assert output.display == "Found 1 Cumulus Linux devices."


@pytest.mark.asyncio
async def test_no_supported_device_names_the_supported_platforms() -> None:
    execute_activity = _dcim_returning(_device_on(Platform.JUNIPER_JUNOS, "border-1"))

    output = await _devices_to_validate(execute_activity, MagicMock(return_value=True))

    assert output.devices == []
    assert "No Cumulus Linux and Arista EOS devices matched" in output.display
    assert "only runs against Cumulus Linux and Arista EOS devices." in output.display


async def _run_led_stage(
    execute_activity: AsyncMock, *devices: NetworkDeviceData
) -> ValidateHardwareWorkflow.GetPlatformInfoStageOutput:
    with (
        patch(f"{_WORKFLOW_MODULE}.workflow.execute_activity", new=execute_activity),
        patch(f"{_WORKFLOW_MODULE}.workflow.patched", new=MagicMock(return_value=True)),
        patch(
            f"{_WORKFLOW_MODULE}.workflow.instance", new=MagicMock(return_value=SimpleNamespace())
        ),
    ):
        return cast(
            ValidateHardwareWorkflow.GetPlatformInfoStageOutput,
            await cast(Any, ValidateHardwareWorkflow.get_environment_led_stage).__wrapped__(
                _workflow_instance(),
                ValidateHardwareWorkflow.GetPlatformInfoStageInput(
                    devices_data={device.id: device for device in devices}
                ),
            ),
        )


@pytest.mark.asyncio
async def test_led_stage_lists_arista_eos_as_unsupported() -> None:
    """EOS reports no LED state, so its devices are listed as unsupported, not validated."""
    execute_activity = AsyncMock(
        return_value=HardwareValidationOutput(info={"LED1": {"color": "green"}})
    )

    output = await _run_led_stage(
        execute_activity,
        _device_on(Platform.CUMULUS_LINUX, "leaf-1"),
        _device_on(Platform.ARISTA_EOS, "mgmt-leaf-1"),
    )

    [led_query] = [call.args[1] for call in execute_activity.await_args_list]
    assert led_query.device_data.name == "leaf-1"
    assert output.devices_data_and_results["mgmt-leaf-1-id"]["error_type"] == "not_found"
    assert "1/2 devices validated" in output.display
    assert "Unsupported Led Endpoints" in output.display


@pytest.mark.asyncio
async def test_led_stage_with_only_arista_eos_does_not_report_passed_checks() -> None:
    execute_activity = AsyncMock()

    output = await _run_led_stage(execute_activity, _device_on(Platform.ARISTA_EOS, "mgmt-leaf-1"))

    execute_activity.assert_not_awaited()
    assert "All LED checks passed" not in output.display
    assert "Unsupported Led Endpoints" in output.display


_PSU_AND_INVENTORY_STAGES = [
    ValidateHardwareWorkflow.get_environment_psu_stage,
    ValidateHardwareWorkflow.get_inventory_stage,
]


async def _run_with_one_failing_device(
    stage: Any, patched: MagicMock
) -> ValidateHardwareWorkflow.GetPlatformInfoStageOutput:
    healthy = _device_on(Platform.ARISTA_EOS, "mgmt-leaf-1")
    broken = _device_on(Platform.ARISTA_EOS, "mgmt-leaf-2")
    execute_activity = AsyncMock(
        side_effect=[
            HardwareValidationOutput(info={"PSU1": {"state": "ok"}}),
            RuntimeError("eAPI unreachable"),
        ]
    )
    with (
        patch(f"{_WORKFLOW_MODULE}.workflow.execute_activity", new=execute_activity),
        patch(f"{_WORKFLOW_MODULE}.workflow.patched", new=patched),
        patch(
            f"{_WORKFLOW_MODULE}.workflow.instance", new=MagicMock(return_value=SimpleNamespace())
        ),
    ):
        return cast(
            ValidateHardwareWorkflow.GetPlatformInfoStageOutput,
            await stage.__wrapped__(
                _workflow_instance(),
                ValidateHardwareWorkflow.GetPlatformInfoStageInput(
                    devices_data={healthy.id: healthy, broken.id: broken}
                ),
            ),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", _PSU_AND_INVENTORY_STAGES, ids=["psu", "inventory"])
async def test_one_failing_device_does_not_fail_the_psu_or_inventory_stage(stage: Any) -> None:
    """Every collector records a failed device as an error row, as the fan stage always did."""
    patched = MagicMock(return_value=True)

    output = await _run_with_one_failing_device(stage, patched)

    patched.assert_any_call(PER_DEVICE_FAILURES_PATCH_ID)
    assert output.devices_info == {"mgmt-leaf-1-id": {"PSU1": {"state": "ok"}}}
    assert output.devices_data_and_results["mgmt-leaf-2-id"]["error"] == "eAPI unreachable"
    assert "1/2 devices validated" in output.display


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", _PSU_AND_INVENTORY_STAGES, ids=["psu", "inventory"])
async def test_failing_device_recorded_before_the_patch_still_fails_the_stage(stage: Any) -> None:
    """A history from before the patch replays with the stage failure it recorded."""
    with pytest.raises(RuntimeError, match="eAPI unreachable"):
        await _run_with_one_failing_device(stage, MagicMock(return_value=False))
