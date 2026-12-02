"""OS-level and configuration isolation auditor for two-assistant setups."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
from typing import Any

from .config import IsolationConfig, expand_path


@dataclass(frozen=True)
class AuditFinding:
    """Single audit issue discovered while checking assistant isolation."""

    code: str
    severity: str  # "error" or "warning"
    message: str
    suggestion: str


@dataclass(frozen=True)
class AuditReport:
    """Aggregated audit report."""

    findings: tuple[AuditFinding, ...]

    @property
    def errors(self) -> tuple[AuditFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> tuple[AuditFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "warning")

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "findings": [
                {
                    "code": f.code,
                    "severity": f.severity,
                    "message": f.message,
                    "suggestion": f.suggestion,
                }
                for f in self.findings
            ],
        }


def paths_overlap(a: Path, b: Path) -> bool:
    """Return True if path a and path b are identical or one is nested inside the other."""
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _covers_path(rules: list[Path], target: Path) -> bool:
    return any(target == rule or target.is_relative_to(rule) for rule in rules)


def audit_isolation(
    config: IsolationConfig,
    *,
    base_dir: Path | None = None,
    home_dir: Path | None = None,
    check_fs: bool = False,
) -> AuditReport:
    """Audit isolation boundaries between the work assistant and private assistant."""
    findings: list[AuditFinding] = []

    if config.work.name.lower() == config.private.name.lower():
        findings.append(
            AuditFinding(
                code="IDENTICAL_NAMES",
                severity="error",
                message=f"Both assistants share the name '{config.work.name}'.",
                suggestion="Give the work and private assistants distinct names.",
            )
        )

    work_ws = expand_path(config.work.workspace_dir, base_dir=base_dir, home_dir=home_dir)
    priv_ws = expand_path(config.private.workspace_dir, base_dir=base_dir, home_dir=home_dir)
    work_cfg = expand_path(config.work.config_dir, base_dir=base_dir, home_dir=home_dir)
    priv_cfg = expand_path(config.private.config_dir, base_dir=base_dir, home_dir=home_dir)
    work_sess = expand_path(config.work.session_dir, base_dir=base_dir, home_dir=home_dir)
    priv_sess = expand_path(config.private.session_dir, base_dir=base_dir, home_dir=home_dir)
    handoff = expand_path(config.handoff_dir, base_dir=base_dir, home_dir=home_dir)

    # 1. Directory separation checks
    if paths_overlap(work_ws, priv_ws):
        findings.append(
            AuditFinding(
                code="WORKSPACE_OVERLAP",
                severity="error",
                message=f"Work workspace ({work_ws}) overlaps private workspace ({priv_ws}).",
                suggestion="Place work and private workspaces in sibling directories with no nesting.",
            )
        )

    if paths_overlap(work_cfg, priv_cfg):
        findings.append(
            AuditFinding(
                code="CONFIG_DIR_OVERLAP",
                severity="error",
                message=f"Work config dir ({work_cfg}) overlaps private config dir ({priv_cfg}).",
                suggestion="Use distinct CLAUDE_CONFIG_DIR paths so credentials and plugins never mix.",
            )
        )

    if paths_overlap(work_sess, priv_sess):
        findings.append(
            AuditFinding(
                code="SESSION_DIR_OVERLAP",
                severity="error",
                message=f"Work session dir ({work_sess}) overlaps private session dir ({priv_sess}).",
                suggestion="Keep conversation logs and memory stores in separate directories.",
            )
        )

    if paths_overlap(handoff, priv_ws):
        findings.append(
            AuditFinding(
                code="HANDOFF_INSIDE_PRIVATE",
                severity="error",
                message=f"Handoff dir ({handoff}) overlaps private workspace ({priv_ws}).",
                suggestion="Store handoff queues outside the private directory.",
            )
        )

    if paths_overlap(handoff, priv_cfg):
        findings.append(
            AuditFinding(
                code="HANDOFF_INSIDE_PRIVATE_CONFIG",
                severity="error",
                message=f"Handoff dir ({handoff}) overlaps private config dir ({priv_cfg}).",
                suggestion="Keep handoff queues separate from private assistant credentials.",
            )
        )

    # 2. Explicit allow/deny rules
    work_allowed = [
        expand_path(p, base_dir=base_dir, home_dir=home_dir) for p in config.work.allowed_paths
    ]
    work_denied = [
        expand_path(p, base_dir=base_dir, home_dir=home_dir) for p in config.work.denied_paths
    ]

    for allowed in work_allowed:
        if paths_overlap(allowed, priv_ws) or paths_overlap(allowed, priv_cfg):
            findings.append(
                AuditFinding(
                    code="WORK_ALLOWS_PRIVATE",
                    severity="error",
                    message=f"Work assistant allowed_paths includes private area ({allowed}).",
                    suggestion="Remove private paths from work.allowed_paths.",
                )
            )

    if not _covers_path(work_denied, priv_ws):
        findings.append(
            AuditFinding(
                code="WORK_MISSING_PRIVATE_DENY",
                severity="error",
                message="Work assistant denied_paths does not explicitly block private.workspace_dir.",
                suggestion="Add private.workspace_dir to work.denied_paths.",
            )
        )

    if not _covers_path(work_denied, priv_cfg):
        findings.append(
            AuditFinding(
                code="WORK_MISSING_PRIVATE_CONFIG_DENY",
                severity="error",
                message="Work assistant denied_paths does not explicitly block private.config_dir.",
                suggestion="Add private.config_dir to work.denied_paths.",
            )
        )

    # 3. Channel plugin separation
    work_channel = config.work.channel_plugin.strip().lower()
    priv_channel = config.private.channel_plugin.strip().lower()
    if not work_channel or work_channel == "local-only":
        findings.append(
            AuditFinding(
                code="WORK_NO_CHANNEL_PLUGIN",
                severity="warning",
                message="Work assistant has no official chat channel plugin configured.",
                suggestion="Set work.channel_plugin (for example 'telegram@claude-plugins-official').",
            )
        )
    if priv_channel and priv_channel != "local-only":
        if priv_channel == work_channel:
            findings.append(
                AuditFinding(
                    code="SHARED_CHAT_CHANNEL",
                    severity="error",
                    message=f"Both assistants use the same chat channel plugin '{config.work.channel_plugin}'.",
                    suggestion="Keep the private assistant local-only or on a completely isolated private channel.",
                )
            )
        else:
            findings.append(
                AuditFinding(
                    code="PRIVATE_EXTERNAL_CHANNEL",
                    severity="warning",
                    message=f"Private assistant exposes external channel '{config.private.channel_plugin}'.",
                    suggestion="Prefer 'local-only' for the private assistant and return one-sentence conclusions via handoff.",
                )
            )

    # 4. OS account isolation
    work_user = config.work.os_user.strip()
    priv_user = config.private.os_user.strip()
    if not work_user or not priv_user:
        findings.append(
            AuditFinding(
                code="OS_USER_UNSPECIFIED",
                severity="warning",
                message="OS user names are not set for both assistants.",
                suggestion="Run each assistant under a separate OS user (or container/sandbox) for strict OS enforcement.",
            )
        )
    elif work_user == priv_user:
        findings.append(
            AuditFinding(
                code="SHARED_OS_USER",
                severity="warning",
                message=f"Both assistants run under the same OS user '{work_user}'.",
                suggestion="Use distinct OS users so file permissions (0700) enforce isolation even if a tool is misconfigured.",
            )
        )

    # 5. Conclusion policy sanity check
    if config.conclusion_policy.max_sentences != 1:
        findings.append(
            AuditFinding(
                code="MULTI_SENTENCE_POLICY",
                severity="error",
                message=f"conclusion_policy.max_sentences is {config.conclusion_policy.max_sentences}; expected 1.",
                suggestion="Set conclusion_policy.max_sentences to 1 so private replies stay a single sentence.",
            )
        )
    if config.conclusion_policy.allow_newlines:
        findings.append(
            AuditFinding(
                code="NEWLINES_ALLOWED",
                severity="error",
                message="conclusion_policy.allow_newlines is enabled.",
                suggestion="Disable allow_newlines to prevent multi-line context dumps.",
            )
        )

    # 6. Optional live filesystem checks
    if check_fs:
        for label, target in (
            ("private.workspace_dir", priv_ws),
            ("private.config_dir", priv_cfg),
            ("private.session_dir", priv_sess),
        ):
            if not target.exists():
                findings.append(
                    AuditFinding(
                        code="MISSING_PRIVATE_DIR",
                        severity="warning",
                        message=f"{label} does not exist yet on disk: {target}",
                        suggestion="Run 'init-layout' or create the directory with chmod 700.",
                    )
                )
                continue
            if target.is_symlink():
                real_target = target.resolve()
                if paths_overlap(real_target, work_ws):
                    findings.append(
                        AuditFinding(
                            code="SYMLINK_ESCAPE",
                            severity="error",
                            message=f"{label} symlink resolves inside work workspace ({real_target}).",
                            suggestion="Replace the symlink with a real isolated directory.",
                        )
                    )
            if os.name == "posix":
                mode = stat.S_IMODE(target.stat().st_mode)
                if mode & 0o077:
                    findings.append(
                        AuditFinding(
                            code="LOOSE_PRIVATE_PERMISSIONS",
                            severity="error",
                            message=f"{label} has permissions {oct(mode)}; group/other access must be removed.",
                            suggestion=f"Restrict permissions with chmod 700 {target}.",
                        )
                    )

    return AuditReport(findings=tuple(findings))


def audit_claude_settings(
    settings_path: str | Path,
    private_dir_tokens: tuple[str, ...] = ("private", "claude-private"),
) -> AuditReport:
    """Verify a work assistant Claude Code settings JSON denies access to private paths."""
    findings: list[AuditFinding] = []
    raw = json.loads(Path(settings_path).read_text(encoding="utf-8"))
    permissions = raw.get("permissions", {})
    deny_rules = [str(r) for r in permissions.get("deny", [])]
    if not deny_rules:
        findings.append(
            AuditFinding(
                code="CLAUDE_NO_DENY_RULES",
                severity="error",
                message="Claude settings file defines no permissions.deny rules.",
                suggestion="Add Read/Edit/Write/Bash deny rules covering your private directories.",
            )
        )
        return AuditReport(findings=tuple(findings))

    required_tools = ("Read", "Edit", "Write")
    for token in private_dir_tokens:
        for tool in required_tools:
            matched = any(
                rule.startswith(f"{tool}(") and token in rule for rule in deny_rules
            )
            if not matched:
                findings.append(
                    AuditFinding(
                        code="CLAUDE_MISSING_TOOL_DENY",
                        severity="error",
                        message=f"Claude settings missing {tool}(...) deny rule for '{token}'.",
                        suggestion=f"Add '{tool}(~/your-space/{token}/**)' to permissions.deny.",
                    )
                )

    return AuditReport(findings=tuple(findings))
