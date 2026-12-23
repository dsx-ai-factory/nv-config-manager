# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
"""Keep tests out of ``src/tests/``, where no test run would collect them."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_src_tests_stays_empty() -> None:
    """``AGENTS.md`` lists where each kind of test belongs."""
    # Bytecode left behind by an older checkout is not a test.
    stray = sorted(
        str(path.relative_to(ROOT))
        for path in (ROOT / "src/tests").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )

    assert not stray, (
        "src/tests/ is not collected by any test run. Move these files to tests/, "
        f"deploy/helm/tests/, or ci/tests/ (see AGENTS.md): {stray}"
    )
