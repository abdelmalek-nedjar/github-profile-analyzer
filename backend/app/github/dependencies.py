# the library names inside a dependency file
#
# versions, scripts and metadata are most of these files and say little about
# what somebody builds with. leaving them out is what lets ten repositories share
# one tool result instead of two of them filling it.

from __future__ import annotations

import json
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable

NONE_LISTED = "(no dependencies listed in this file)"

# the leading name in "django>=5", "uvicorn[standard]" and "torch @ https://..."
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_GO_MODULE = re.compile(r"(?:require\s+)?(\S+)\s+v\d\S*")

Groups = dict[str, list[str]]


def summarise(filename: str, text: str) -> str | None:
    # none means we could not read it, which is not the same as listing nothing
    try:
        # windows editors put an invisible mark first, and it breaks every parser
        groups = _READERS[filename](text.removeprefix("\ufeff"))
    except (ValueError, TypeError, AttributeError):
        return None
    lines = [f"{group}: {', '.join(names)}" for group, names in groups.items() if names]
    return "\n".join(lines) or NONE_LISTED


def _python_names(lines: Iterable[object]) -> list[str]:
    names = []
    for line in lines:
        # a dependency group can include another one, which is a table not a name
        if not isinstance(line, str):
            continue
        if "://" in line and " @ " not in line:
            names.append(line)
            continue
        found = _NAME.match(line)
        if found:
            names.append(found.group())
    return names


def _package_json(text: str) -> Groups:
    data = json.loads(text)
    keys = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
    return {key: list(data.get(key) or {}) for key in keys}


def _requirements(text: str) -> Groups:
    # a space before the hash, because a link can carry one of its own
    lines = [re.split(r"(?:^|\s)#", line)[0].strip() for line in text.splitlines()]
    # a leading dash is an instruction to pip, such as -r base.txt
    return {"dependencies": _python_names(x for x in lines if not x.startswith("-"))}


def _pyproject(text: str) -> Groups:
    data = tomllib.loads(text)
    project = data.get("project") or {}
    tool = data.get("tool") or {}
    poetry = tool.get("poetry") or {}

    groups: Groups = defaultdict(list)
    groups["dependencies"] += _python_names(project.get("dependencies") or [])
    groups["dependencies"] += [n for n in poetry.get("dependencies") or {} if n != "python"]
    for table in (project.get("optional-dependencies"), data.get("dependency-groups")):
        for group, lines in (table or {}).items():
            groups[group] += _python_names(lines)
    for group, body in (poetry.get("group") or {}).items():
        groups[group] += body.get("dependencies") or {}
    # where both tools kept them before groups existed
    groups["dev"] += poetry.get("dev-dependencies") or {}
    groups["dev"] += _python_names((tool.get("uv") or {}).get("dev-dependencies") or [])
    return groups


def _go_mod(text: str) -> Groups:
    names = []
    for line in text.splitlines():
        # indirect means a dependency of a dependency, so not a choice they made
        if "// indirect" in line:
            continue
        found = _GO_MODULE.fullmatch(line.split("//")[0].strip())
        if found:
            names.append(found.group(1))
    return {"dependencies": names}


def _cargo(text: str) -> Groups:
    data = tomllib.loads(text)
    workspace = data.get("workspace") or {}
    return {
        "dependencies": [*(data.get("dependencies") or {}),
                         *(workspace.get("dependencies") or {})],
        "dev-dependencies": list(data.get("dev-dependencies") or {}),
        "build-dependencies": list(data.get("build-dependencies") or {}),
    }


_READERS = {
    "package.json": _package_json,
    "requirements.txt": _requirements,
    "pyproject.toml": _pyproject,
    "go.mod": _go_mod,
    "Cargo.toml": _cargo,
}
