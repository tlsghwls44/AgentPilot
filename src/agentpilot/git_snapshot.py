"""Observe a local checkout without loading repository config or running filters."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from agentpilot.profiles import restricted
from agentpilot.storage import local_path


class Unavailable(Exception):
    """Only fixed diagnostic codes may cross the observation boundary."""


def require(condition, reason="unsupported_checkout"):
    if not condition:
        raise Unavailable(reason)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def valid_baseline(snapshot):
    """Validate persisted metadata before probing Git or rendering any fields."""

    def hex_id(value, size=64):
        return (
            isinstance(value, str) and len(value) == size and re.fullmatch("[0-9a-f]+", value)
        )

    groups = ("staged", "unstaged", "untracked")
    if not isinstance(snapshot, dict) or snapshot.keys() != {
        "scope",
        "branch",
        "head",
        *groups,
    }:
        return False
    if not hex_id(snapshot["scope"]) or not hex_id(snapshot["head"], 40):
        return False
    if snapshot["branch"] is not None and not hex_id(snapshot["branch"]):
        return False
    for key in groups:
        pair = snapshot[key]
        if not isinstance(pair, list) or len(pair) != 2:
            return False
        count, fingerprint = pair
        if type(count) is not int or count < 0 or not hex_id(fingerprint):
            return False
    return True


def identity(path):
    info = path.stat()
    require(info.st_ino)
    return str(path), info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)


def layout(root, *, owned_lock=None):
    marker = local_path(root / ".git")
    admin = common = marker
    if marker.is_file():
        prefix, _, raw = marker.read_text("utf8").strip().partition(": ")
        require(prefix == "gitdir" and Path(raw).is_absolute())
        admin = local_path(Path(raw))
        common = admin.parent.parent
        require(admin.parent.name == "worktrees" and common.name == ".git")
        require(local_path(admin / "commondir").read_text().strip() == "../..")
        require(Path(local_path(admin / "gitdir").read_text("utf8").strip()) == marker)
    require(common.is_dir() and local_path(admin / "index").is_file())
    require(local_path(common / "config").is_file())
    require(not local_path(admin / "config.worktree").exists())
    for name in (
        "index.lock",
        "HEAD.lock",
        "MERGE_HEAD",
        "rebase-merge",
        "rebase-apply",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "sequencer",
        "BISECT_START",
    ):
        if name == "index.lock" and owned_lock is not None:
            require(identity(local_path(admin / name)) == owned_lock, "git_busy")
        else:
            require(not (admin / name).exists(), "git_busy")
    require(not local_path(common / "objects/info/alternates").exists())
    require(not local_path(common / "objects/info/http-alternates").exists())
    require(not local_path(common / "reftable").exists())
    return admin, common, digest([identity(p) for p in (root, marker, admin, common)])


def head_at(admin, common):
    head = local_path(admin / "HEAD").read_text("utf8").strip()
    branch = None
    if head.startswith("ref: refs/heads/"):
        ref = head[5:]
        require(not any(x in ref for x in ("..", "\\", ":", "//", "@{")))
        require(
            all(x and not x.startswith(".") and not x.endswith(".lock") for x in ref.split("/"))
        )
        branch = digest(ref)
        path = local_path(common / ref)
        require(not path.with_name(path.name + ".lock").exists(), "git_busy")
        if path.is_file():
            head = path.read_text("ascii").strip()
        else:
            packed = local_path(common / "packed-refs")
            require(packed.is_file(), "unresolved_head")
            head = next(
                (
                    s.split(" ")[0]
                    for s in packed.read_text("utf8").splitlines()
                    if s.endswith(" " + ref)
                ),
                "",
            )
    require(re.fullmatch("[0-9a-f]{40}", head), "unresolved_head")
    return branch, head


def check_tree(folder, *, checkout=False):
    # Reject links before Git enumerates objects or per-directory ignore rules.
    with os.scandir(folder) as entries:
        for item in entries:
            if checkout and item.name == ".git":
                continue
            info = item.stat(follow_symlinks=False)
            require(
                not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
            if stat.S_ISDIR(info.st_mode):
                require(item.name.lower() != ".git")
                check_tree(item.path)
            else:
                require(stat.S_ISREG(info.st_mode) and item.name.lower() != ".git")


def executable(root):
    require(not restricted(), "profile_offline")
    for entry in os.get_exec_path():
        folder = Path(entry)
        if not folder.is_absolute():
            continue
        try:
            folder = local_path(folder)
        except (OSError, ValueError):
            continue
        if folder.is_relative_to(root):
            continue
        git = shutil.which(str(folder / ("git.exe" if os.name == "nt" else "git")))
        if git:
            return str(local_path(Path(git))) if os.name == "nt" else git
    raise Unavailable("git_missing")


def inventory(root, admin, common, head):
    git = executable(root)
    objects = local_path(common / "objects")
    check_tree(objects)
    check_tree(root, checkout=True)
    exclude = local_path(common / "info/exclude")
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    # tempfile's automatic directory selection can probe the checkout with a write.
    location = os.getenv("TMPDIR") or os.getenv("TEMP") or os.getenv("TMP")
    parent = Path(location or ("/tmp" if os.name != "nt" else ""))
    require(parent.is_absolute(), "unsafe_temp_directory")
    parent = local_path(parent)
    require(not parent.is_relative_to(root) and not parent.is_relative_to(common))
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        # No source, objects, index or local config are copied. Git sees a
        # disposable repository with only a detached HEAD and empty refs.
        scratch = Path(tmp)
        (scratch / "refs").mkdir()
        (scratch / "HEAD").write_text(head + "\n", "ascii")
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_OPTIONAL_LOCKS="0",
            GIT_NO_LAZY_FETCH="1",
            GIT_ALLOW_PROTOCOL="",
            GIT_INDEX_FILE=str(admin / "index"),
            GIT_OBJECT_DIRECTORY=str(objects),
            HOME=tmp,
            XDG_CONFIG_HOME=tmp,
        )

        def read(*args):
            result = subprocess.run(
                [
                    git,
                    "--git-dir=" + tmp,
                    "--work-tree=" + str(root),
                    "-c",
                    "core.excludesFile=" + (str(exclude) if exclude.is_file() else os.devnull),
                    *args,
                ],
                cwd=tmp,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
            )
            require(not result.returncode and not result.stderr, "git_error")
            if args[0] == "config":
                return result.stdout
            if args[0] == "cat-file":
                require(result.stdout.strip() == b"commit", "unresolved_head")
                return
            require(not result.stdout or result.stdout.endswith(b"\0"), "git_error")
            return result.stdout.split(b"\0")[:-1]

        # Parse only local keys, never follow includes or load config as Git settings.
        config = ("config", "--no-includes", "--file", str(common / "config"))
        keys = read(*config, "--name-only", "--list", "-z").lower().split(b"\0")
        require(
            not any(
                k.startswith((b"include.", b"includeif.", b"extensions."))
                or k in (b"core.worktree", b"core.sparsecheckout")
                for k in keys
            )
        )
        if b"core.bare" in keys:
            require(read(*config, "--bool", "--get", "core.bare").strip() == b"false")
        read("cat-file", "-t", head)
        tree = read("ls-tree", "-rz", head)
        index = read("ls-files", "--stage", "-v", "-z")
        others = read("ls-files", "--others", "--exclude-standard", "-z")
    return tree, index, others


def entries(rows, staged):
    out = {}
    for row in rows:
        metadata, name = row.split(b"\t", 1)
        if staged:
            tag, mode, oid, stage = metadata.split()
            require(tag == b"H" and stage == b"0")
        else:
            mode, kind, oid = metadata.split()
            require(kind == b"blob")
        require(mode in (b"100644", b"100755"))
        out[name.decode()] = (mode.decode(), oid.decode())
    return out


def blob(root, name):
    require(not Path(name).anchor and ".." not in Path(name).parts and ":" not in name)
    path = local_path(root / name)
    require(path.is_relative_to(root))
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode))
    sha = hashlib.sha1(f"blob {info.st_size}\0".encode(), usedforsecurity=False)
    with path.open("rb") as file:
        while block := file.read(1024 * 1024):
            sha.update(block)
        require(file.tell() == info.st_size, "observation_race")
    require(path.stat().st_mtime_ns == info.st_mtime_ns, "observation_race")
    return sha.hexdigest()


def index_stamp(admin):
    index = (admin / "index").stat()
    return index.st_ino, index.st_size, index.st_mtime_ns


def sample(root, expected_scope, *, owned_lock=None, paths=None):
    admin, common, scope = layout(root, owned_lock=owned_lock)
    require(expected_scope is None or scope == expected_scope, "worktree_identity_changed")
    stamp = index_stamp(admin)
    branch, head = head_at(admin, common)
    tree, index, others = inventory(root, admin, common, head)
    base, cached = entries(tree, False), entries(index, True)
    staged = {
        k: cached.get(k) for k in base.keys() | cached.keys() if base.get(k) != cached.get(k)
    }
    unstaged = {}
    for name, (_, oid) in cached.items():
        actual = blob(root, name)
        if actual != oid:
            unstaged[name] = actual
    untracked = {name.decode(): blob(root, name.decode()) for name in others}
    require(None not in untracked.values(), "observation_race")
    require((branch, head) == head_at(admin, common), "observation_race")
    require(layout(root, owned_lock=owned_lock)[2] == scope, "observation_race")
    require(index_stamp(admin) == stamp, "observation_race")
    if paths is not None:
        require(set(staged) == set(paths) and len(paths) == len(staged), "scope_mismatch")
        require(not unstaged and not untracked, "unreviewed_changes")
    return {
        "scope": scope,
        "branch": branch,
        "head": head,
        **({"tree_digest": digest(cached)} if paths is not None else {}),
        **{
            key: [len(items), digest(items)]
            for key, items in (
                ("staged", staged),
                ("unstaged", unstaged),
                ("untracked", untracked),
            )
        },
    }


def observe(project, worktree, expected_scope=None):
    require(not restricted(), "profile_offline")
    try:
        require(project["git_marker"] and worktree.is_absolute(), "unverified_worktree")
        root = local_path(worktree)
        require(root == Path(project["path"]), "wrong_worktree")
        first = sample(root, expected_scope)
        require(first == sample(root, first["scope"]), "observation_race")
        return first
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise Unavailable("git_error") from None
