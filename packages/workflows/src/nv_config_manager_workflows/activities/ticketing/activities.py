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
"""Ticketing activity implementations."""

from __future__ import annotations

from temporalio import activity
from temporalio.exceptions import ApplicationError

from nv_config_manager_workflows.activities.ticketing.helpers import (
    normalize_issue,
)
from nv_config_manager_workflows.activities.ticketing.models import (
    AddCommentInput,
    AddCommentOutput,
    UploadAttachmentInput,
    UploadAttachmentOutput,
    ValidateTicketInput,
    ValidateTicketOutput,
)
from nv_config_manager_workflows.activity_outcomes import ActivityDependency, activity_dependency
from nv_config_manager_workflows.clients.ticketing.jira import JiraClientError
from nv_config_manager_workflows.runtime import get_ticketing_provider


@activity.defn
@activity_dependency(ActivityDependency.EXTERNAL)
async def validate_ticket(activity_input: ValidateTicketInput) -> ValidateTicketOutput:
    """Confirm the ticket exists and return its key metadata."""
    try:
        async with get_ticketing_provider(activity_input.ticketing_platform) as provider:
            issue = await provider.validate_issue(activity_input.issue_key)
    except JiraClientError as exc:
        raise ApplicationError(str(exc), non_retryable=True) from exc

    summary, status, url = normalize_issue(issue)
    return ValidateTicketOutput(summary=summary, status=status, url=url)


@activity.defn
@activity_dependency(ActivityDependency.EXTERNAL)
async def upload_attachment(activity_input: UploadAttachmentInput) -> UploadAttachmentOutput:
    """Upload a file as a direct attachment on the ticket."""
    async with get_ticketing_provider(activity_input.ticketing_platform) as provider:
        result = await provider.upload_attachment(
            activity_input.issue_key,
            activity_input.filename,
            activity_input.content,
            activity_input.content_type,
        )
    return UploadAttachmentOutput(attachment_id=result, attachment_url=result)


@activity.defn
@activity_dependency(ActivityDependency.EXTERNAL)
async def add_ticket_comment(activity_input: AddCommentInput) -> AddCommentOutput:
    """Post a plain-text comment on the ticket."""
    async with get_ticketing_provider(activity_input.ticketing_platform) as provider:
        comment_id = await provider.add_comment(activity_input.issue_key, activity_input.body)
    return AddCommentOutput(comment_id=comment_id)
