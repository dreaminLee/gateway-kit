"""Windows 防火墙脚本与期望规则清单。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config


def firewall_entries(config: Config) -> tuple[tuple[str, int], ...]:
    entries: set[tuple[str, int]] = {("tcp", config.machine.http_port)}
    if config.machine.tls == "internal":
        entries.add(("tcp", config.machine.https_port))
    for service in config.services:
        if not service.enabled:
            continue
        entries.add(("tcp", config.service_ports[service.slug]))
        for l4 in service.l4:
            last = l4.port_end if l4.port_end is not None else l4.port
            for port in range(l4.port, last + 1):
                entries.add((l4.proto, port))
        for direct in service.direct_ports:
            entries.add((direct.proto, direct.port))
    return tuple(sorted(entries, key=lambda item: (item[1], item[0])))


def render_firewall_expected(config: Config) -> str:
    return "".join(f"{proto} {port}\n" for proto, port in firewall_entries(config))


def render_firewall_ps1(config: Config, header: str) -> str:
    return f"""{header}
[CmdletBinding(SupportsShouldProcess = $true)]
param()

$ErrorActionPreference = 'Stop'

$principal = New-Object Security.Principal.WindowsPrincipal `
    ([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {{
    Write-Host 'Administrator privileges are required. Run:'
    $elevated = '  powershell -NoProfile -ExecutionPolicy Bypass -File "{{0}}"'
    Write-Host ($elevated -f $PSCommandPath)
    exit 1
}}

$expected = Join-Path -Path $PSScriptRoot -ChildPath 'firewall.expected.txt'
if (-not (Test-Path -LiteralPath $expected)) {{
    Write-Error "Missing $expected"
    exit 1
}}

$rules = @()
foreach ($line in Get-Content -LiteralPath $expected) {{
    $line = $line.Trim()
    if (-not $line) {{ continue }}
    $parts = $line -split '\\s+'
    if ($parts.Count -ne 2 -or
        $parts[0] -notin @('tcp', 'udp') -or
        $parts[1] -notmatch '^\\d+$') {{
        Write-Error "Invalid firewall.expected.txt line: $line"
        exit 1
    }}
    $rules += [pscustomobject]@{{ Proto = $parts[0]; Port = [int]$parts[1] }}
}}

foreach ($rule in $rules) {{
    $name = "gateway-kit-$($rule.Proto)-$($rule.Port)"
    $existing = Get-NetFirewallHyperVRule -Name $name -ErrorAction SilentlyContinue
    if ($existing -and $PSCmdlet.ShouldProcess($name, 'Remove existing rule')) {{
        Remove-NetFirewallHyperVRule -Name $name
    }}
    if ($PSCmdlet.ShouldProcess($name, 'Create rule')) {{
        $parameters = @{{
            Name = $name
            DisplayName = $name
            Direction = 'Inbound'
            Protocol = $rule.Proto.ToUpper()
            LocalPorts = $rule.Port
            Action = 'Allow'
        }}
        New-NetFirewallHyperVRule @parameters
    }}
}}

Write-Host ("gateway-kit firewall rules: {{0}}" -f $rules.Count)
"""
