/*
 * SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/** A long ZTP boot script for exercising the file viewer. All values are placeholders. */
export function bootScript(deviceUuid: string, release: string): string {
  const url = `http://192.0.2.10/v1/device/${deviceUuid}`;
  return `#!/bin/bash
# Without pipefail a pipeline reports only its last command's status, so a failing
# \`nv ... | awk ...\` looks successful and the ERR trap never fires. Pipelines whose
# first stage may legitimately fail are guarded individually below.
set -o pipefail
function error() {
  echo -e "\\e[0;33mERROR: The ZTP script failed while running the command $BASH_COMMAND at line $BASH_LINENO.\\e[0m" >&2
  exit 1
}
function term() {
  echo "Received SIGTERM/SIGINT; ZTP script aborting." >&2
  sync
  exit 143
}
# \`systemctl is-system-running\` exits non-zero for stopping, degraded and starting alike,
# so its status cannot distinguish a shutdown. Piping it into grep is worse under pipefail,
# where the non-zero systemctl status masks a successful match and the check silently never
# fires. Compare the printed state instead.
function system_is_stopping() {
  local state
  # A non-zero status alone means nothing here ("degraded" reports fine and still exits
  # non-zero), but empty output means systemd could not answer at all. Late in shutdown the
  # bus is already gone, which is precisely the case this guard exists to catch, so treat an
  # unanswered probe as stopping rather than provisioning blind.
  if ! state=$(systemctl is-system-running 2>/dev/null) && [ -z "$state" ]; then
    echo "Could not read system state from systemd; assuming a shutdown is in progress."
    return 0
  fi
  case "$state" in
    stopping|offline) return 0 ;;
    *) return 1 ;;
  esac
}
function retry_curl() {
  local max_attempts=5
  local attempt=1
  local exit_code=0
  local output=""

  while [ $attempt -le $max_attempts ]; do
    echo "Attempt $attempt of $max_attempts: curl $*" >&2
    # Retry 5xx errors from the server
    output=$(curl --retry 5 --retry-delay 5 "$@" 2>/dev/null)
    exit_code=$?

    if [ $exit_code -eq 0 ]; then
      echo "$output"
      return 0
    elif [ $exit_code -eq 7 ]; then
      echo "curl failed with exit code 7 (connection failed) on attempt $attempt" >&2
      if [ $attempt -lt $max_attempts ]; then
        echo "Retrying in 10 seconds..." >&2
        sleep 10
      fi
    else
      echo "curl failed with exit code $exit_code on attempt $attempt" >&2
      return $exit_code
    fi

    attempt=$((attempt + 1))
  done

  echo "curl command failed after $max_attempts attempts" >&2
  return $exit_code
}
# Log all output from this script
exec >> /var/log/autoprovision 2>&1
date "+%FT%T ztp starting script $0"
# /var/log/autoprovision is appended to across reboots, so consecutive runs are
# indistinguishable without this. A repeated boot_id means ZTP relaunched the payload on
# the same boot; a new one means the device really rebooted between attempts.
echo "boot_id=$(cat /proc/sys/kernel/random/boot_id) pid=$$ ppid=$PPID"
trap error ERR
trap term TERM INT
# Refuse to provision a box that is already going down. A config apply racing an in-flight
# shutdown can leave partial state, and any reboot requested below would be redundant.
# Exit non-zero so ZTP does not record the run as complete; it runs again on the next boot.
if system_is_stopping; then
  echo "System is stopping; refusing to run ZTP provisioning on this boot."
  exit 1
fi
# Check current image and upgrade firmware first if needed
if ! grep -q "VERSION_ID=${release}" /etc/os-release; then
  # Load firmware with onie and reboot, DHCP will run after reboot
  FIRMWARE_URL="${url}/firmware"
  # onie-install only stages and activates the image; the reboot is what installs it. If
  # ZTP relaunches this payload before that reboot lands, re-running onie-install would
  # \`rm -rf\` the already-activated installer and re-download the whole image, so ask for
  # the reboot again instead. The marker lives on /run (tmpfs), so it is gone after a
  # real reboot and only ever suppresses staging within a single boot.
  STAGED_MARKER="/run/ztp-firmware-staged"
  if [ -e "$STAGED_MARKER" ]; then
    echo "Firmware already staged on this boot; requesting reboot instead of re-staging"
    sync
    reboot
    exit 1
  fi
  # onie-install stages the image into /var/lib/cumulus/installer (the path is hardcoded).
  # On platforms where /var is a small partition, free space after baseline can be under
  # the image's needs and staging fails mid-copy with a cryptic ENOSPC. Gate on free space
  # up front so a shortfall fails with one clear line instead. Staging is deliberately not
  # redirected elsewhere: ONIE reads the installer back from this hardcoded path after the
  # reboot, so staging onto another filesystem risks orphaning the image.
  STAGE_PARENT="/var/lib/cumulus"
  REQUIRED_KB=1258291              # ~1.2G: current image (~1GB) + staging/extraction headroom
  stage_avail() { df -k "$1" | awk 'END {print $4}'; }
  STAGE_AVAIL=$(stage_avail "$STAGE_PARENT")
  echo "Free on $STAGE_PARENT before staging: \${STAGE_AVAIL}KB (need >= \${REQUIRED_KB}KB)"
  if [ "$STAGE_AVAIL" -lt "$REQUIRED_KB" ]; then
    echo "FATAL: insufficient space to stage firmware. $STAGE_PARENT has \${STAGE_AVAIL}KB free, need \${REQUIRED_KB}KB. Resolve /var sizing before retrying."
    exit 1
  fi
  if /usr/cumulus/bin/onie-install -fa -i "$FIRMWARE_URL"; then
    touch "$STAGED_MARKER"
    echo "Firmware staged; rebooting to install"
    sync
    reboot
  else
    echo "Firmware installation failed with exit code $?"
  fi
  # \`reboot\` only queues the shutdown and returns, so without this the script used to
  # keep provisioning an image that is about to be replaced. Exit non-zero either way: nothing below
  # can be applied on this boot, and ZTP must not record the run as complete while the
  # device is still on the old image. The installed image boots factory-fresh and ZTP
  # provisions it from scratch.
  exit 1
fi
#Add Debian Repositories
grep -qxF "deb http://http.us.debian.org/debian buster main" /etc/apt/sources.list || \\
  echo "deb http://http.us.debian.org/debian buster main" >> /etc/apt/sources.list
grep -qxF "deb http://security.debian.org/ buster/updates main" /etc/apt/sources.list || \\
  echo "deb http://security.debian.org/ buster/updates main" >> /etc/apt/sources.list
# Update Package Cache
# Disabling for now
# apt-get update -y
# Create a temporary breakglass user
echo "Creating breakglass user"
useradd --groups cdrom,floppy,sudo,audio,dip,video,plugdev --shell /bin/bash --create-home breakglass || echo "breakglass user already exists"
echo 'breakglass:EXAMPLE_PASSWORD_HASH' | chpasswd --encrypted
# Cleanup any non-NVUE users
for USER in cumulus nv-config-manager ; do
    if id -u "$USER"; then
        # A user that is not NVUE-controlled is exactly what this loop deletes, and for
        # such a user \`nv show system aaa user\` itself exits non-zero. Under pipefail that
        # would trip the ERR trap and abort provisioning, so treat any failure as "no role".
        # awk (rather than \`grep role | awk\`) keeps a no-match from failing the pipeline.
        APPLIED_ROLE=$(nv show system aaa user "$USER" | awk '/role/ {print $3}') || APPLIED_ROLE=""
        if [ "$APPLIED_ROLE" = "" ]; then
            echo "The $USER is not cumulus controlled, deleting..."
            userdel -r "$USER"
        fi
    else
        echo "User $USER does not exist, skipping..."
    fi
done
# Validate Serial Number before applying configuration
SERIAL=$(nv show platform | awk '/serial-number/ {print $2}')
JSON_PAYLOAD=$(SERIAL="$SERIAL" python3 -c 'import json, os; print(json.dumps({"serial": os.environ["SERIAL"]}))')
retry_curl --fail -H "Content-Type: application/json" -d "$JSON_PAYLOAD" \\
${url}/validate_serial
#Load configuration from ZTP server
retry_curl --fail ${url}/config/startup.yaml -o /tmp/startup.yaml
nv config replace /tmp/startup.yaml
nv config apply -y
#Reload DHCP to pick up the applied configuration
dhclient -r
#Reload interfaces to apply loaded config
ifreload -fa
# Move state to Provisioned in Nautobot
retry_curl -X POST ${url}/provisioned
# Delete breakglass user
echo "Cleaning up breakglass user"
userdel -r breakglass
# CUMULUS-AUTOPROVISIONING
exit 0
`;
}
