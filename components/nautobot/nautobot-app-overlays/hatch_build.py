# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Include the repository license when building overlays from a checkout."""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    """Use the root license without adding a second copy to the source tree."""

    def initialize(self, version: str, build_data: dict) -> None:
        """Add the root license to artifacts built directly from the checkout."""
        project = Path(self.root)
        # Hatch includes a package-local LICENSE automatically when building
        # inside the production image or from an unpacked source distribution.
        if (project / "LICENSE").is_file():
            return

        # The development image mounts the project at /source and keeps /LICENSE.
        license_path = (project / "../../../LICENSE").resolve()
        if not license_path.is_file():
            message = "The overlays build needs the repository LICENSE or an unpacked source distribution"
            raise FileNotFoundError(message)

        if self.target_name == "sdist":
            destination = "LICENSE"
        else:
            name = self.metadata.core.name.replace("-", "_")
            destination = f"{name}-{self.metadata.version}.dist-info/licenses/LICENSE"
        mapping = "force_include_editable" if version == "editable" else "force_include"
        build_data.setdefault(mapping, {})[str(license_path)] = destination
