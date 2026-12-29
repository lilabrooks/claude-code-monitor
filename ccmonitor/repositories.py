"""Snapshot local Git ownership once per recorded directory. Rebuilds use only the snapshot."""
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from .context_history import project_id


def _checkout(path, git, env):
    """Resolve the nearest checkout and its shared Git directory, including linked worktrees."""
    try:
        result = subprocess.run(
            [git, "-C", str(path), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, timeout=3, check=True)
        top, common = map(Path, os.fsdecode(result.stdout).splitlines())
        if not top.is_absolute() or not common.is_absolute():
            return None
        top, common = top.resolve(strict=True), common.resolve(strict=True)
        return top, common, path.resolve(strict=True).relative_to(top).parts
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None


def discover(calls, scope):
    """Only Git evidence joins directories. A recorded parent is a display hint."""
    paths = {cwd: Path(cwd) for cwd in dict.fromkeys(c.cwd for c in calls if c.cwd)
             if Path(cwd).is_absolute() and not cwd.startswith(("//", "\\\\"))}
    identities = {path: project_id(scope, cwd) for cwd, path in paths.items()}
    git = shutil.which("git")
    # In particular, ignore inherited GIT_DIR, GIT_WORK_TREE and GIT_COMMON_DIR.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    catalog, suffixes, counts = {}, {}, Counter()
    checked = {}
    for cwd, path in paths.items():
        identity = project_id(scope, cwd)
        if path in checked:
            catalog[identity] = catalog[checked[path]]
            continue
        checked[path] = identity
        # Do not walk up from a missing directory. It might have been a nested repo.
        try:
            exists = path.is_dir()
        except (ValueError, OSError):
            exists = False
        checkout = _checkout(path, git, env) if exists and git else None
        if not checkout:
            item = {"status": "unverified" if exists else "historical"}
            if path.parent != path and path.parent in identities:
                item["parent"] = identities[path.parent]
            catalog[identity] = item
            continue
        top, common, parts = checkout
        repo = common.parent if common.name == ".git" else common
        repo_id = project_id(scope, "repo:" + str(common))
        tree_id = project_id(scope, "tree:" + str(top))
        catalog[identity] = dict(status="git", repoId=repo_id, treeId=tree_id, repo=repo.name,
                                 tree=top.name, main=top == repo, root=not parts)
        suffixes[identity] = (tree_id, parts)
        counts.update((tree_id, parts[i:]) for i in range(len(parts)))
    # Only expose enough of a relative suffix to distinguish sibling directories.
    for identity, (tree_id, parts) in suffixes.items():
        if parts:
            width = next((i for i in range(1, len(parts) + 1) if counts[tree_id, parts[-i:]] == 1), len(parts))
            catalog[identity]["suffix"] = list(parts[-width:])
    return catalog


def display_info(item, names):
    """Allowlist data for the HTML. Keep opaque membership even in numbered mode."""
    if not isinstance(item, dict):
        return {}

    def valid_id(key):
        return isinstance(item.get(key), str) and re.fullmatch("[0-9a-f]{64}", item[key])

    def label(value):
        return value.strip() if isinstance(value, str) and not re.search(r"[/\\\x00-\x1f]", value) else ""

    if item.get("status") != "git" or not all(valid_id(k) for k in ("repoId", "treeId")):
        result = {"status": "historical" if item.get("status") == "historical" else "unverified"}
        if names and valid_id("parent"):
            result["parent"] = item["parent"]
        return result
    result = dict(status="git", repoId=item["repoId"], treeId=item["treeId"],
                  main=item.get("main") is True, root=item.get("root") is True)
    if names:
        result.update(repo=label(item.get("repo")), tree=label(item.get("tree")))
        if isinstance(item.get("suffix"), list):
            result["suffix"] = " › ".join(filter(None, map(label, item["suffix"])))
    return result
