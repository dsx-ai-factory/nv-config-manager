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
"""Atomic queue claims alongside the legacy boolean queued flag."""

from __future__ import annotations

from enum import IntEnum
from typing import TYPE_CHECKING

from nv_config_manager_infrastructure.redis import async_result

if TYPE_CHECKING:
    from nv_config_manager.common.client.redis import RedisClient


QUEUED_FLAG_TTL_SECONDS = 60
# A pending claim younger than the JetStream publish timeout belongs to a
# publish that is still running. It normally confirms or is released within
# milliseconds, so another producer waits for it instead of failing its event.
IN_FLIGHT_GRACE_SECONDS = 5.0
IN_FLIGHT_POLL_SECONDS = 0.1


class QueueState(IntEnum):
    """Redis outcomes: only confirmed publication is a successful duplicate."""

    AVAILABLE = 0
    UNCERTAIN = 1
    CONFIRMED = 2
    CLAIMED = 3


class QueueClaimPendingError(Exception):
    """A pending or legacy-only flag cannot prove a render was published."""


# TODO(2.0): Remove the legacy <device>_queued boolean key and dual-key handling
# in the next major release. Retain its value and 60-second TTL throughout 1.x
# for old publishers/consumers; ownership and publication state live separately.
def queue_keys(device_uuid: str) -> tuple[str, str]:
    """Keep old clients' key untouched; put new state in its companion key."""
    return f"{device_uuid}_queued", f"{device_uuid}_queue_claim"


_STATE_SCRIPT = """
local legacy = redis.call('GET', KEYS[1])
local claim = redis.call('GET', KEYS[2])
local state = 0
if claim then
    if #claim == 42 and string.match(claim, '^confirmed:%x+$') then
        -- An old consumer may have removed only the legacy key. That render
        -- was published and has started; permit a follow-up claim.
        if legacy then state = 2 end
    else
        -- Pending, malformed, and unknown-version claims all fail closed.
        state = 1
    end
elseif legacy then
    state = 1
end
if state == 0 and ARGV[1] ~= '' then
    redis.call('SET', KEYS[1], '1', 'EX', ARGV[2])
    redis.call('SET', KEYS[2], 'pending:' .. ARGV[1], 'EX', ARGV[2])
    return 3
end
return state
"""

_CONFIRM_SCRIPT = """
if redis.call('GET', KEYS[2]) ~= 'pending:' .. ARGV[1] then return 0 end
local legacy_ttl = redis.call('PTTL', KEYS[1])
local claim_ttl = redis.call('PTTL', KEYS[2])
if legacy_ttl == -2 then
    -- A fast old consumer already started the acknowledged publication.
    redis.call('DEL', KEYS[2])
    return 0
end
if legacy_ttl <= 0 or claim_ttl <= 0 then return 0 end
redis.call('SET', KEYS[2], 'confirmed:' .. ARGV[1], 'PX', math.min(legacy_ttl, claim_ttl))
return 1
"""

_RELEASE_SCRIPT = """
local claim = redis.call('GET', KEYS[2])
if ARGV[1] == '' then
    -- A tokenless legacy message may retire a confirmed publication: this can
    -- cause an extra render, but avoids stale confirmed metadata masking an
    -- old producer's fresh flag. Leave pending/unknown ownership intact, but
    -- clear the legacy hint so late confirmation cannot bless a recycled flag.
    if claim and not (#claim == 42 and string.match(claim, '^confirmed:%x+$')) then
        return redis.call('DEL', KEYS[1])
    end
    return redis.call('DEL', KEYS[1], KEYS[2])
end
if claim == 'pending:' .. ARGV[1] or claim == 'confirmed:' .. ARGV[1] then
    return redis.call('DEL', KEYS[1], KEYS[2])
end
return 0
"""

# Pending claims are written with the full flag TTL and never extended, so the
# time already spent from that TTL is the claim's age.
_IN_FLIGHT_SCRIPT = """
local claim = redis.call('GET', KEYS[1])
if not claim or not (#claim == 40 and string.match(claim, '^pending:%x+$')) then return 0 end
local ttl = redis.call('PTTL', KEYS[1])
if ttl < 0 then return 0 end
if tonumber(ARGV[1]) * 1000 - ttl < tonumber(ARGV[2]) then return 1 end
return 0
"""


async def queue_state(client: RedisClient, device_uuid: str, token: str = "") -> QueueState:
    """Inspect both keys or atomically claim an available device with a token."""
    value = await async_result(
        client.redis.eval(
            _STATE_SCRIPT, 2, *queue_keys(device_uuid), token, QUEUED_FLAG_TTL_SECONDS
        )
    )
    if not isinstance(value, int):
        raise TypeError("Redis queue-state script returned a non-integer result")
    return QueueState(value)


async def confirm_queue_claim(client: RedisClient, device_uuid: str, token: str) -> None:
    """Confirm only this pending claim without extending either key's lifetime."""
    await async_result(client.redis.eval(_CONFIRM_SCRIPT, 2, *queue_keys(device_uuid), token))


async def release_queue_claim(client: RedisClient, device_uuid: str, token: str | None) -> None:
    """Clear this owner; legacy messages may retire only confirmed or legacy flags."""
    if token is not None and (not isinstance(token, str) or not token):
        # Malformed metadata is not permission to take the legacy cleanup path.
        return
    await async_result(client.redis.eval(_RELEASE_SCRIPT, 2, *queue_keys(device_uuid), token or ""))


async def claim_in_flight(client: RedisClient, device_uuid: str) -> bool:
    """Return whether another producer's publish for this device is still running.

    Legacy-only, malformed, and older pending claims cannot confirm soon, so
    they are not worth waiting for.
    """
    value = await async_result(
        client.redis.eval(
            _IN_FLIGHT_SCRIPT,
            1,
            queue_keys(device_uuid)[1],
            QUEUED_FLAG_TTL_SECONDS,
            int(IN_FLIGHT_GRACE_SECONDS * 1000),
        )
    )
    return value == 1
