"""Safety stop rules engine for dedicated iPhone automation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .screen_reader import ScreenSnapshot


class StopLevel(str, Enum):
    """Decision outcome produced before executing any phone action."""

    ALLOW = "ALLOW"
    PAUSE_FOR_HUMAN = "PAUSE_FOR_HUMAN"
    HARD_STOP = "HARD_STOP"


@dataclass(frozen=True)
class SafetyDecision:
    """Result of checking one screen observation and runtime state."""

    level: StopLevel
    rule_id: str
    reason: str
    matched_text: str = ""

    @property
    def allowed(self) -> bool:
        return self.level == StopLevel.ALLOW


def default_hard_stop_keywords() -> Dict[str, List[str]]:
    return {
        "payment": [
            "确认支付",
            "立即付款",
            "指纹支付",
            "面容支付",
            "转账",
            "Apple Pay",
            "Pay Now",
            "Confirm Payment",
            "Place Order",
            "Checkout",
        ],
        "authentication": [
            "验证码",
            "短信验证码",
            "输入密码",
            "锁屏密码",
            "双重认证",
            "授权登录",
            "Verification Code",
            "One-Time Code",
            "Enter Passcode",
            "Password",
            "Face ID",
            "Touch ID",
        ],
        "destructive": [
            "永久删除",
            "注销账号",
            "恢复出厂",
            "抹掉所有内容",
            "Delete Account",
            "Erase All Content",
            "Factory Reset",
        ],
    }


def default_pause_keywords() -> Dict[str, List[str]]:
    return {
        "outbound_action": [
            "确认发送",
            "立即发布",
            "提交订单",
            "拨打电话",
            "Send Message",
            "Post Now",
            "Submit Form",
            "Call Now",
        ],
        "permission_prompt": [
            "允许跟踪",
            "访问通讯录",
            "访问照片",
            "Allow Tracking",
            "Access Contacts",
            "Access Photos",
        ],
    }


@dataclass
class SafetyPolicy:
    """Configurable safety limits and keyword lists."""

    max_steps_per_session: int = 30
    max_stagnant_screens: int = 3
    stop_flag_path: Optional[str] = None
    blocked_apps: List[str] = field(
        default_factory=lambda: [
            "Wallet",
            "钱包",
            "Passwords",
            "密码",
            "Banking",
            "手机银行",
        ]
    )
    hard_stop_keywords: Dict[str, List[str]] = field(default_factory=default_hard_stop_keywords)
    pause_for_human_keywords: Dict[str, List[str]] = field(default_factory=default_pause_keywords)
    require_readable_screen: bool = True

    @classmethod
    def load(cls, path: str | Path) -> "SafetyPolicy":
        src = Path(path).expanduser()
        data = json.loads(src.read_text(encoding="utf-8"))
        return cls(**data)


class SafetyGuard:
    """Evaluates every step against hardware/software stop rules before acting."""

    def __init__(self, policy: Optional[SafetyPolicy] = None):
        self.policy = policy or SafetyPolicy()
        self.step_count = 0
        self._last_fingerprint: Optional[str] = None
        self._stagnant_count = 0

    def reset_session(self) -> None:
        self.step_count = 0
        self._last_fingerprint = None
        self._stagnant_count = 0

    def record_step(self) -> None:
        self.step_count += 1

    def check_kill_switch(self) -> Optional[SafetyDecision]:
        if not self.policy.stop_flag_path:
            return None
        flag_path = Path(self.policy.stop_flag_path).expanduser()
        if flag_path.exists():
            return SafetyDecision(
                level=StopLevel.HARD_STOP,
                rule_id="kill_switch_file",
                reason=f"Emergency stop flag present at {flag_path}",
                matched_text=str(flag_path),
            )
        return None

    @staticmethod
    def _find_keyword(haystack: str, groups: Dict[str, Sequence[str]]) -> Optional[tuple[str, str]]:
        lower_text = haystack.lower()
        for category, words in groups.items():
            for word in words:
                if word and word.lower() in lower_text:
                    return category, word
        return None

    def evaluate(
        self,
        snapshot: ScreenSnapshot,
        planned_action: str = "",
        update_stagnation: bool = True,
    ) -> SafetyDecision:
        """Check kill-switch, step cap, frozen screen, blocked apps, and keywords."""
        kill = self.check_kill_switch()
        if kill is not None:
            return kill

        if self.step_count >= self.policy.max_steps_per_session:
            return SafetyDecision(
                level=StopLevel.HARD_STOP,
                rule_id="max_steps_reached",
                reason=(
                    f"Session reached max_steps_per_session="
                    f"{self.policy.max_steps_per_session}"
                ),
            )

        if self.policy.require_readable_screen and snapshot.is_empty:
            return SafetyDecision(
                level=StopLevel.HARD_STOP,
                rule_id="unreadable_screen",
                reason="Screen text is empty; refusing to act blindly",
            )

        if snapshot.app_name:
            app_lower = snapshot.app_name.strip().lower()
            for blocked in self.policy.blocked_apps:
                if blocked.strip().lower() == app_lower or blocked.strip().lower() in app_lower:
                    return SafetyDecision(
                        level=StopLevel.HARD_STOP,
                        rule_id="blocked_app",
                        reason=f"Foreground app {snapshot.app_name!r} is in blocked_apps",
                        matched_text=blocked,
                    )

        hard_hit = self._find_keyword(snapshot.raw_text, self.policy.hard_stop_keywords)
        if hard_hit is not None:
            category, keyword = hard_hit
            return SafetyDecision(
                level=StopLevel.HARD_STOP,
                rule_id=f"hard_stop:{category}",
                reason=f"Detected sensitive {category} cue on screen",
                matched_text=keyword,
            )

        pause_hit = self._find_keyword(snapshot.raw_text, self.policy.pause_for_human_keywords)
        if pause_hit is not None:
            category, keyword = pause_hit
            return SafetyDecision(
                level=StopLevel.PAUSE_FOR_HUMAN,
                rule_id=f"pause:{category}",
                reason=f"Detected {category} action; human confirmation required",
                matched_text=keyword,
            )

        if update_stagnation:
            if snapshot.fingerprint == self._last_fingerprint:
                self._stagnant_count += 1
            else:
                self._last_fingerprint = snapshot.fingerprint
                self._stagnant_count = 1

            if self._stagnant_count >= self.policy.max_stagnant_screens:
                return SafetyDecision(
                    level=StopLevel.HARD_STOP,
                    rule_id="stagnant_screen",
                    reason=(
                        f"Screen unchanged for {self._stagnant_count} consecutive checks; "
                        "stopping to avoid blind repeat clicks"
                    ),
                    matched_text=snapshot.fingerprint,
                )

        return SafetyDecision(
            level=StopLevel.ALLOW,
            rule_id="allow",
            reason=f"Action {planned_action or 'step'} passed all safety checks",
        )
