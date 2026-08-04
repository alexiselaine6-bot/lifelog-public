"""
Local machine -> events

Three cheap retroactive sources sitting on your disk already:

    --vault PATH    Obsidian notes: created (YAML frontmatter or ctime) + modified
    --git PATH      every commit across every repo found under PATH
    --shell         bash/zsh history, but only if timestamps were being recorded

    python -m importers.local --vault ~/vault --git ~/projects --shell

Shell history caveat: bash only stores timestamps if HISTTIMEFORMAT was set.
If yours wasn't, you get commands with no time and they're skipped. Set it now
so future-you has the data:  export HISTTIMEFORMAT='%s '
"""

import argparse
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db  # noqa: E402

SKIP_DIRS = {".git", ".obsidian", "node_modules", "__pycache__", ".trash", ".venv"}
FM_CREATED = re.compile(r"^created:\s*['\"]?(\S+)['\"]?", re.MULTILINE)


def vault_events(root):
    root = Path(root).expanduser()
    if not root.is_dir():
        print(f"    no such directory: {root}")
        return
    for p in root.rglob("*.md"):
        if SKIP_DIRS & set(p.parts):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        rel = str(p.relative_to(root))

        created = None
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")[:800]
            if head.startswith("---"):
                m = FM_CREATED.search(head)
                if m:
                    try:
                        created = datetime.fromisoformat(
                            m.group(1).replace("Z", "+00:00")
                        )
                    except ValueError:
                        pass
        except OSError:
            pass
        # No ctime fallback. OneDrive Files On-Demand rewrites ctime whenever
        # it hydrates a file, so walking the vault to read it corrupts the very
        # field we'd be reading. Frontmatter or nothing.
        if created is not None:
            yield (db.iso(created), "obsidian", "note_created", rel,
                   {"path": rel, "bytes": st.st_size, "from": "frontmatter"})
        yield (db.iso(datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)),
               "obsidian", "note_modified", rel,
               {"path": rel, "bytes": st.st_size})


def git_events(root):
    root = Path(root).expanduser()
    repos = [p.parent for p in root.rglob(".git") if p.is_dir()]
    if root.joinpath(".git").is_dir() and root not in repos:
        repos.append(root)
    print(f"    {len(repos)} repos")
    for repo in repos:
        try:
            out = subprocess.run(
                ["git", "-C", str(repo), "log", "--all", "--no-merges",
                 "--pretty=format:%H%x1f%aI%x1f%an%x1f%s%x1f%d"],
                capture_output=True, text=True, timeout=120,
            ).stdout
        except Exception:
            continue
        for line in out.splitlines():
            parts = line.split("\x1f")
            if len(parts) < 4:
                continue
            sha, iso_ts, author, subject = parts[:4]
            try:
                dt = datetime.fromisoformat(iso_ts)
            except ValueError:
                continue
            yield (db.iso(dt), "git", "commit", sha,
                   {"repo": repo.name, "author": author, "subject": subject,
                    "sha": sha[:12]})


def shell_events():
    files = [Path.home() / ".bash_history", Path.home() / ".zsh_history"]
    for f in files:
        if not f.exists():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()
        shell = "zsh" if "zsh" in f.name else "bash"
        pending_ts = None
        n = 0
        for line in lines:
            if shell == "zsh" and line.startswith(": "):
                # : <epoch>:<elapsed>;<command>
                try:
                    meta, cmd = line[2:].split(";", 1)
                    ts = int(meta.split(":")[0])
                except (ValueError, IndexError):
                    continue
                n += 1
                yield (db.from_unix(ts), "shell", "command", f"{shell}:{ts}:{n}",
                       {"cmd": cmd.strip()[:500], "shell": shell})
            elif line.startswith("#") and line[1:].strip().isdigit():
                pending_ts = int(line[1:].strip())
            elif pending_ts:
                n += 1
                yield (db.from_unix(pending_ts), "shell", "command",
                       f"{shell}:{pending_ts}:{n}",
                       {"cmd": line.strip()[:500], "shell": shell})
                pending_ts = None
        if n == 0:
            print(f"    {f.name}: no timestamps recorded, skipped")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", help="Obsidian vault root")
    ap.add_argument("--git", help="directory to scan for git repos")
    ap.add_argument("--shell", action="store_true")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    if not any([args.vault, args.git, args.shell]):
        ap.error("pick at least one of --vault / --git / --shell")

    with db.store(args.db) as conn:
        for label, gen in [
            ("obsidian", vault_events(args.vault) if args.vault else None),
            ("git", git_events(args.git) if args.git else None),
            ("shell", shell_events() if args.shell else None),
        ]:
            if gen is None:
                continue
            print(f"  {label}")
            seen, inserted = db.insert_many(conn, gen)
            print(f"    {seen:,} seen, {inserted:,} new")
        db.mark_run(conn, "local")


if __name__ == "__main__":
    main()
