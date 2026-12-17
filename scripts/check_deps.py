"""依赖声明一致性检查（CI 用）。

权威来源约定：
- pyproject.toml [project].dependencies 与 optional-dependencies：安装/可选依赖的权威定义。
- requirements/*.txt：面向部署环境的可复现清单，必须与 pyproject 对齐。

检查项：
1. requirements.txt 的包集合 == [project].dependencies 的包集合。
2. requirements/dev.txt 覆盖 [dev] 的包集合（可多 -r base.txt）。
3. requirements/pi.txt 覆盖 [pi] 的包集合。
4. 版本下限一致（同名包在两处的 >= 下限必须相同）。

仅用标准库（Python 3.11+ 内置 tomllib），无第三方依赖。
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"


def _norm(name: str) -> str:
    """归一化包名：小写，- 和 _ 等价。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_req_line(line: str) -> tuple[str, str | None] | None:
    """从一行 requirement 解析出 (包名, 最低版本)。忽略注释 / -r / 空行。"""
    line = line.strip()
    if not line or line.startswith("#") or line.startswith("-"):
        return None
    # 去掉行内注释
    line = line.split("#", 1)[0].strip()
    if not line:
        return None
    m = re.match(r"^([A-Za-z0-9_.-]+)\s*(.*)$", line)
    if not m:
        return None
    name, rest = m.group(1), m.group(2)
    ge = re.search(r">=\s*([0-9][0-9A-Za-z.]*)", rest)
    return _norm(name), (ge.group(1) if ge else None)


def _from_pyproject(specs: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for spec in specs:
        parsed = _parse_req_line(spec)
        if parsed:
            out[parsed[0]] = parsed[1]
    return out


def _from_requirements(path: Path) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parsed = _parse_req_line(line)
        if parsed:
            out[parsed[0]] = parsed[1]
    return out


def main() -> int:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    project = data["project"]
    optional = project.get("optional-dependencies", {})

    runtime = _from_pyproject(project.get("dependencies", []))
    req_txt = _from_requirements(ROOT / "requirements.txt")
    dev_py = _from_pyproject(optional.get("dev", []))
    dev_txt = _from_requirements(ROOT / "requirements" / "dev.txt")
    pi_py = _from_pyproject(optional.get("pi", []))
    pi_txt = _from_requirements(ROOT / "requirements" / "pi.txt")

    errors: list[str] = []

    # 1. 运行时依赖必须完全一致（requirements.txt 是 Web 部署清单）
    if set(runtime) != set(req_txt):
        errors.append(
            f"requirements.txt 与 [project].dependencies 包名不一致："
            f"仅 pyproject={sorted(set(runtime) - set(req_txt))}，"
            f"仅 txt={sorted(set(req_txt) - set(runtime))}"
        )

    # 2/3. dev/pi：pyproject 声明的包必须出现在对应 txt（txt 可额外声明系统相关项）
    for label, py, txt in (("dev", dev_py, dev_txt), ("pi", pi_py, pi_txt)):
        missing = set(py) - set(txt)
        if missing:
            errors.append(f"requirements/{label}.txt 缺少 pyproject [{label}] 声明的包：{sorted(missing)}")

    # 4. 版本下限一致（两边都写了 >= 时）
    for label, py, txt in (("runtime", runtime, req_txt), ("dev", dev_py, dev_txt), ("pi", pi_py, pi_txt)):
        for name in set(py) & set(txt):
            a, b = py[name], txt[name]
            if a and b and a != b:
                errors.append(f"{label}: {name} 版本下限不一致（pyproject={a}, txt={b}）")

    if errors:
        for e in errors:
            print(f"[deps] 不一致：{e}", file=sys.stderr)
        return 1

    print(f"deps ok: runtime={len(runtime)} dev={len(dev_py)} pi={len(pi_py)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
