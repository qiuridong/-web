"""公测版本地导航检查；默认不输入凭据，不点击签到，不连接服务器节点。"""

# ruff: noqa: RUF001, RUF002

from __future__ import annotations

import argparse
import getpass
import hashlib
import importlib.util
import json
import logging
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True, help="Local ADB executable")
    parser.add_argument("--avd", default="poc34")
    parser.add_argument("--output", type=Path, required=True, help="New private evidence directory")
    parser.add_argument("--bind-existing", action="store_true", help="Interactive one-time binding AFTER the operator manually logs into the beta")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    script = root / "scripts/dmgongheguo"
    sys.path.insert(0, str(script))
    spec = importlib.util.spec_from_file_location("dmg_beta_probe_main", script / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    from helpers.beta_app import (
        BINDING_PATH,
        BetaDriver,
        account_digest,
        check_environment,
        normalized_account,
        read_binding,
        validate_binding,
        verify_identity,
        write_binding,
    )
    from helpers.beta_ui import PACKAGE, BetaError

    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=False)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logger = logging.getLogger("beta-local-probe")

    class NavigationOnlyDriver(BetaDriver):
        def tap(self, action, states):
            if action not in {"start", "close_announcement", "nav_我的", "nav_任务", "open_login", "confirm_login", "close_signin"}:
                raise BetaError("导航检查禁止登录提交、签到和其它业务动作")
            return super().tap(action, states)

    adb = module.AdbClient(args.adb, module.LOCKED_SERIAL, logger)
    lifecycle, _ = module._build_lifecycle({"manage_emulator": False, "stop_emulator_after_run": False, "emulator_avd": args.avd}, args.adb, adb.serial, logger)
    result = {"checkin_clicked": False, "credentials_entered": False, "production_touched": False}
    with module.ExclusiveFileLock(module.LOCK_PATH, 0, logger):
        lifecycle.ensure_ready()
        result["environment"] = check_environment(adb)
        driver = NavigationOnlyDriver(adb, timeout=90)
        driver.launch(force=True)
        profile = driver.navigate("my")
        result["my"] = profile.summary()
        if args.bind_existing:
            if profile.name != "my_logged_in":
                raise BetaError("请先在当前本地 AVD 手工登录公测版，再执行绑定；本工具不会输入或提交密码")
            account = normalized_account({"account": getpass.getpass("当前公测版已登录账号（邮箱/手机号，不回显）：")})
            print("请在模拟器中核对：当前账号就是上面输入的账号。此步骤仅写入独立公测版绑定，不修改正式版数据。")
            if input("确认无误请输入 BIND：").strip() != "BIND":
                raise BetaError("未确认，不写入账户绑定")
            confirmed = driver.navigate("my")
            binding = {"schema": 1, "package": PACKAGE, "avd_name": args.avd,
                       "account_sha256": account_digest(account), "identity_sha256": profile.identity}
            verify_identity(binding, confirmed)
            existing = read_binding(adb)
            if existing:
                validate_binding(existing, args.avd)
                if existing != binding:
                    raise BetaError("已有不同账户绑定，禁止覆盖；请使用正式运行的受控换绑流程")
            else:
                write_binding(adb, args.output, binding)
            result["binding"] = {"confirmed": True, "path": BINDING_PATH}
        elif profile.name == "my_logged_out":
            result["login"] = driver.navigate("login").summary()
            adb.key("4")
            result["my_after_back"] = driver.navigate("my").summary()
        result["task"] = driver.navigate("task").summary()
    result["source_sha256"] = {name: hashlib.sha256((script / "helpers" / name).read_bytes()).hexdigest()
                               for name in ("beta_ui.py", "beta_app.py")}
    (args.output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
