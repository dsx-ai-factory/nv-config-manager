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
"""Render tests for public reference templates."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from jinja2 import DictLoader
from nv_config_manager_dcim import RenderData, RenderDataExtension

from nv_config_manager_templates import render as render_module
from nv_config_manager_templates.dataclasses.interface import ConnectedDevice
from nv_config_manager_templates.filters import FilterException, TemplateConfigurationException
from nv_config_manager_templates.filters.device import uuid as device_uuid
from nv_config_manager_templates.filters.device import ztp_servers
from nv_config_manager_templates.render import Renderer

RESOURCES_DIR = Path(__file__).resolve().parents[1] / "resources"
EXPECTED_CONFIG_DIR = RESOURCES_DIR / "expected_config"
RENDER_DATA_DIR = RESOURCES_DIR / "render-data"


def test_connected_device_peer_group_is_provider_neutral() -> None:
    """The shared model derives peer groups without organization-specific aliases."""
    device = ConnectedDevice(
        name="peer-01",
        role="edge-router",
        asn=None,
        tags=[],
        peer_ipv4=None,
        peer_ipv6=None,
    )

    assert device.peer_group == "EDGE-ROUTER"


def test_conflicting_filter_registration_is_a_configuration_error(monkeypatch) -> None:
    """Broken filter registration must not be reported as invalid device input."""
    module = SimpleNamespace(example_filter=lambda value: value)
    monkeypatch.setattr(render_module, "FILTER_MODULES", [module, module])
    with pytest.raises(TemplateConfigurationException, match="Conflicting filter names"):
        Renderer(enable_plugins=False)


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Generate render tests from expected_config/{device}/{firmware_version}/{entrypoint}."""
    if "expected_config" not in metafunc.fixturenames:
        return

    tests = []
    ids = []
    for device_dir in sorted(path for path in EXPECTED_CONFIG_DIR.iterdir() if path.is_dir()):
        render_data_path = RENDER_DATA_DIR / f"{device_dir.name}.json"
        if not render_data_path.is_file():
            continue
        for version_dir in sorted(path for path in device_dir.iterdir() if path.is_dir()):
            for config_path in sorted(path for path in version_dir.iterdir() if path.is_file()):
                tests.append(
                    (render_data_path, version_dir.name, f"{config_path.name}.j2", config_path)
                )
                ids.append(f"{device_dir.name}/{version_dir.name}/{config_path.name}")

    metafunc.parametrize(
        "render_data_input,firmware_version,entrypoint,expected_config", tests, ids=ids
    )


def test_rendered_config(
    render_data_input: Path,
    firmware_version: str,
    entrypoint: str,
    expected_config: Path,
) -> None:
    """Test rendering a template using portable provider-neutral data."""
    os.environ["NV_CONFIG_MANAGER_SKIP_VAULT"] = "1"

    with render_data_input.open(encoding="utf-8") as file:
        render_data = RenderData.from_cache(json.load(file))
    render_data = render_data.model_copy(
        update={
            "device": render_data.device.model_copy(
                update={
                    "firmware": render_data.device.firmware.model_copy(
                        update={"desired_version": firmware_version}
                    )
                }
            )
        }
    )

    expected_output = expected_config.read_text(encoding="utf-8")

    renderer = Renderer()
    template = next(
        template
        for template in renderer.list_entrypoints(render_data.device)
        if template.endswith(f"/{entrypoint}")
    )

    output = renderer.render(template, render_data)

    if template.endswith(".yaml.j2"):
        try:
            yaml.safe_load(output)
        except yaml.scanner.ScannerError as exc:
            pytest.fail(f"Rendered configuration did not produce valid YAML: {exc}")

    assert output.rstrip() == expected_output.rstrip()


def test_missing_site_aggregate_fails_edge_render() -> None:
    """Edge templates must fail when the required Site-Aggregate prefix is missing."""
    os.environ["NV_CONFIG_MANAGER_SKIP_VAULT"] = "1"

    with (RENDER_DATA_DIR / "a09-u28-p01-bleaf-01.json").open(encoding="utf-8") as file:
        render_data = RenderData.from_cache(json.load(file))
    render_data = render_data.model_copy(
        update={
            "device": render_data.device.model_copy(
                update={
                    "firmware": render_data.device.firmware.model_copy(
                        update={"desired_version": "5.16.1"}
                    )
                }
            ),
            "location": render_data.location.model_copy(
                update={
                    "address_space": render_data.location.address_space.model_copy(
                        update={"prefixes": ()}
                    )
                }
            ),
        }
    )

    renderer = Renderer()
    template = next(
        template
        for template in renderer.list_entrypoints(render_data.device)
        if template.endswith("/startup.yaml.j2")
    )

    with pytest.raises(FilterException, match="Found no aggregates in role 'Site-Aggregate'"):
        renderer.render(template, render_data)


def test_mlnx_management_address_is_required_before_split(
    public_leaf_data,
    public_location_data,
) -> None:
    """An unaddressed management interface reports its field, not a Jinja error."""
    device = public_leaf_data.model_copy(
        update={
            "interfaces": tuple(
                interface.model_copy(update={"addresses": ()})
                if interface.name == "eth0"
                else interface
                for interface in public_leaf_data.interfaces
            ),
        }
    )
    with pytest.raises(FilterException) as caught:
        Renderer(enable_plugins=False).render(
            "mlnx-os/role-common/base/full-config.j2",
            RenderData(device=device, location=public_location_data),
        )
    assert device.identity.name in str(caught.value)
    assert "device.interfaces[name=eth0].primary_ipv4" in str(caught.value)


@pytest.mark.parametrize("expression", ["device_data.services.ztp", "device_data.absent_field"])
def test_template_required_filter_prevents_null_method_access(
    expression,
    public_leaf_data,
    public_location_data,
) -> None:
    """Both explicit nulls and Jinja undefined values produce field diagnostics."""
    device = public_leaf_data.model_copy(
        update={
            "services": public_leaf_data.services.model_copy(update={"ztp": None}),
        }
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = DictLoader(
        {
            "required-test.j2": "{{ ("
            + expression
            + '|required("device.example", device_data)).split("/") }}',
        }
    )
    with pytest.raises(FilterException, match="device.example"):
        renderer.render(
            "required-test.j2", RenderData(device=device, location=public_location_data)
        )


def test_renderer_exposes_plugin_extension_data(public_leaf_data, public_location_data) -> None:
    """Plugin filters receive extension data, not provider cache envelope metadata."""
    render_data = RenderData(
        device=public_leaf_data,
        location=public_location_data,
        plugin_data={
            "example": RenderDataExtension(
                schema="example.render-data",
                version=1,
                data={"enabled": True},
            )
        },
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = DictLoader(
        {"extension-test.j2": "{{ plugin_data.example.enabled }}"}
    )

    assert renderer.render("extension-test.j2", render_data) == "True"


@pytest.mark.parametrize(
    ("firmware_version", "expected_command"),
    [
        (
            "5.16.1",
            "retry_command nv action fetch system file-path /tmp/startup.yaml",
        ),
        (
            "5.14.0",
            "retry_command curl",
        ),
    ],
)
def test_cumulus_sftp_startup_download_uses_default_vrf_without_eth0_address(
    public_leaf_data,
    public_location_data,
    firmware_version: str,
    expected_command: str,
) -> None:
    """Rendered SFTP commands use the front-panel default VRF when eth0 is unaddressed."""
    interfaces = tuple(
        interface.model_copy(update={"addresses": ()})
        if interface.name.lower() == "eth0"
        else interface
        for interface in public_leaf_data.interfaces
    )
    device = public_leaf_data.model_copy(
        update={
            "interfaces": interfaces,
            "firmware": public_leaf_data.firmware.model_copy(
                update={"desired_version": firmware_version}
            ),
        }
    )
    render_data = RenderData(device=device, location=public_location_data)
    renderer = Renderer(enable_plugins=False)
    template = next(
        path for path in renderer.list_entrypoints(device) if path.endswith("/boot-script.j2")
    )

    boot_script = renderer.render(template, render_data)

    assert expected_command in boot_script
    assert "/device/c9e574df-2295-4258-b5b2-16247b6e3aa7/startup.yaml" in boot_script
    if firmware_version == "5.16.1":
        assert "file-permissions 600 \\\n  vrf default" in boot_script
    else:
        assert "ip vrf exec default" not in boot_script
        assert "touch /tmp/startup.yaml\nchmod 600 /tmp/startup.yaml" in boot_script


def test_arista_users_include_renders_one_sha512_secret_per_account(
    public_leaf_data, public_location_data, monkeypatch
) -> None:
    """The EOS account lines the password rotation validator expects."""
    monkeypatch.setenv("NV_CONFIG_MANAGER_SKIP_VAULT", "1")
    render_data = RenderData(device=public_leaf_data, location=public_location_data)

    output = Renderer().render("arista-eos/role-common/include/users.j2", render_data)

    lines = [line for line in output.splitlines() if line.strip()]
    credentials = sorted(public_leaf_data.access.credentials, key=lambda c: c.username)
    assert len(lines) == len(credentials) > 0
    for line, credential in zip(lines, credentials, strict=True):
        role = (credential.role or "").strip() or "network-admin"
        privilege = 15 if role == "network-admin" else 1
        assert re.fullmatch(
            rf"username {re.escape(credential.username)} privilege {privilege} "
            rf"role {re.escape(role)} secret sha512 \$6\$H0QFj2rx\$[./A-Za-z0-9]+",
            line,
        ), line


def test_arista_users_include_sets_the_root_password_with_aaa_root(
    public_leaf_data, public_location_data, monkeypatch
) -> None:
    """EOS sets the root password with "aaa root secret", which root rotation expects."""
    monkeypatch.setenv("NV_CONFIG_MANAGER_SKIP_VAULT", "1")
    root = public_leaf_data.access.credentials[0].model_copy(update={"username": "root"})
    device = public_leaf_data.model_copy(
        update={"access": public_leaf_data.access.model_copy(update={"credentials": (root,)})}
    )
    render_data = RenderData(device=device, location=public_location_data)

    output = Renderer().render("arista-eos/role-common/include/users.j2", render_data)

    lines = [line for line in output.splitlines() if line.strip()]
    assert len(lines) == 1
    assert re.fullmatch(r"aaa root secret sha512 \$6\$H0QFj2rx\$[./A-Za-z0-9]+", lines[0]), lines[0]


def test_arista_users_include_gives_privilege_15_only_to_network_admin(
    public_leaf_data, public_location_data, monkeypatch
) -> None:
    """Accounts with any role other than network-admin get privilege 1."""
    monkeypatch.setenv("NV_CONFIG_MANAGER_SKIP_VAULT", "1")
    first = public_leaf_data.access.credentials[0]
    credentials = (
        first.model_copy(update={"username": "admin1", "role": "network-admin"}),
        first.model_copy(update={"username": "ops1", "role": "network-operator"}),
    )
    device = public_leaf_data.model_copy(
        update={"access": public_leaf_data.access.model_copy(update={"credentials": credentials})}
    )
    render_data = RenderData(device=device, location=public_location_data)

    output = Renderer().render("arista-eos/role-common/include/users.j2", render_data)

    lines = [line for line in output.splitlines() if line.strip()]
    assert lines[0].startswith("username admin1 privilege 15 role network-admin secret sha512 ")
    assert lines[1].startswith("username ops1 privilege 1 role network-operator secret sha512 ")


def test_arista_boot_script_provisions_from_the_ztp_service(
    public_leaf_data, public_location_data
) -> None:
    """The EOS ZeroTouch script fetches everything from the device's own ZTP endpoints."""
    os.environ["NV_CONFIG_MANAGER_SKIP_VAULT"] = "1"
    render_data = RenderData(device=public_leaf_data, location=public_location_data)

    output = Renderer().render("arista-eos/role-common/base/boot-script.j2", render_data)

    assert output.startswith("#!/bin/bash\n")
    assert "trap error ERR\n" in output
    assert "set -o pipefail\n" in output
    assert f'ZTP_SERVER="http://{ztp_servers(public_leaf_data)[0]}"' in output
    assert f'DEVICE_URL="$ZTP_SERVER/v1/device/{device_uuid(public_leaf_data)}"' in output
    assert f'DESIRED_FIRMWARE="{public_leaf_data.firmware.desired_version}"' in output
    for endpoint in ("validate_serial", "firmware", "firmware/checksum", "provisioned"):
        assert f'"$DEVICE_URL/{endpoint}"' in output, endpoint
    # The configuration carries password hashes, so it comes over SFTP, never HTTP.
    assert (
        f'CONFIG_URL="sftp://{ztp_servers(public_leaf_data)[0]}:2222/device/'
        f'{device_uuid(public_leaf_data)}/full-config"'
    ) in output
    assert '--output /mnt/flash/startup-config.ztp "$CONFIG_URL"' in output
    assert '"$DEVICE_URL/config/full-config"' not in output
    assert (
        "rm -f /mnt/flash/startup-config.nvcm-backup /mnt/flash/zerotouch-config.nvcm-backup"
        in output
    )
    assert "boot system flash:" in output
    assert "mv /mnt/flash/startup-config.ztp /mnt/flash/startup-config" in output
    assert output.rstrip().endswith("exit 0")


def test_arista_boot_script_reports_provisioned_after_the_reload(
    public_leaf_data, public_location_data
) -> None:
    """The provisioned report waits for the reload: a one-shot rc.eos sends it once eAPI is up."""
    os.environ["NV_CONFIG_MANAGER_SKIP_VAULT"] = "1"
    render_data = RenderData(device=public_leaf_data, location=public_location_data)

    output = Renderer().render("arista-eos/role-common/base/boot-script.j2", render_data)

    main, _, rest = output.partition("cat > /mnt/flash/rc.eos.ztp <<EOF")
    hook, _, tail = rest.partition("\nEOF\nchmod +x /mnt/flash/rc.eos.ztp")
    assert hook, "the boot script writes no rc.eos"
    assert "/provisioned" not in main + tail, "the script reports provisioned before EOS reloads"
    assert '"$DEVICE_URL/provisioned"' in hook
    assert 'DEVICE_URL="$DEVICE_URL"' in hook
    assert "rm -f /mnt/flash/rc.eos" in hook
    assert "show management api http-commands | json" in hook
    # After the reload the management port is in a VRF; the report must leave from it.
    assert 'netns=(ip netns exec "ns-$vrf")' in hook
    assert '"${netns[@]}" curl' in hook
    assert ") < /dev/null > /dev/null 2>&1 &" in hook
    # rc.eos is put in place last, so a script that fails earlier leaves no report behind.
    assert tail.lstrip("\n").startswith("mv /mnt/flash/rc.eos.ztp /mnt/flash/rc.eos")
