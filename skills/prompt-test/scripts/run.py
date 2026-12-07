"""Run one exact prompt in a fresh Codex workspace outside the prompt archive."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SCRIPT = Path(__file__).resolve()
PROMPTS = SCRIPT.parents[3] / "prompts"
PROFILE = "prompt-test"


def read_prompt(source):
    if source == "-":
        return "inline", sys.stdin.buffer.read()

    relative = Path(source)
    if relative.parts[:1] == ("prompts",):
        relative = Path(*relative.parts[1:])
    if not relative.name or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("请指定 prompts/ 内的提示词文件")
    if not relative.suffix:
        relative = relative.with_suffix(".txt")
    path = (PROMPTS / relative).resolve()
    if not path.is_relative_to(PROMPTS) or not path.is_file():
        raise ValueError(f"找不到 prompts/ 内的文件：{relative}")
    case = relative.with_suffix("") if relative.stem not in (".", "..") else relative
    return str(case), path.read_bytes()


def run_case(prompt, case_root, model=None, effort=None, inputs=()):
    if not prompt.decode("utf-8").strip() or b"\0" in prompt:
        raise ValueError("提示词必须是非空 UTF-8 文本")
    executable = shutil.which("codex")
    if not executable:
        raise ValueError("找不到 Codex CLI")
    codex = str(Path(executable).resolve(strict=True))

    case_root.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now().strftime("%Y%m%d-%H%M%S-")
    run = Path(tempfile.mkdtemp(prefix=prefix, dir=case_root)).resolve()
    work = run / "work"
    scratch = run / "tmp"
    work.mkdir()
    scratch.mkdir()
    snapshot = run / "prompt.txt"
    snapshot.write_bytes(prompt)
    print(f"本轮产物目录 {work}", flush=True)

    env = {**os.environ, "PWD": str(work), "TMPDIR": str(scratch)}
    env.pop("OLDPWD", None)
    env.pop("CODEX_THREAD_ID", None)
    filesystem = (
        '{":minimal"="read",":workspace_roots"="write",":tmpdir"="write",'
        + json.dumps(codex, ensure_ascii=False) + '="read"}'
    )
    profile = [
        "-c", f'default_permissions="{PROFILE}"',
        "-c", f"permissions.{PROFILE}.filesystem={filesystem}",
    ]
    probe = (
        'set -eu\n'
        'printf ok > "$1"\n'
        'cat "$1" > /dev/null\n'
        'for outside in "$2" "$3"; do\n'
        '  if cat "$outside" > /dev/null 2>&1; then exit 1; fi\n'
        'done'
    )
    with tempfile.NamedTemporaryFile(dir=work) as inside:
        result = subprocess.run(
            [
                codex, "sandbox", "--include-managed-config", "-P", PROFILE, *profile,
                "--", "/bin/sh", "-c", probe, "probe", inside.name, str(snapshot), str(SCRIPT),
            ],
            cwd=work, env=env,
        )
        if result.returncode or Path(inside.name).read_bytes() != b"ok":
            raise ValueError("文件隔离检查失败，已停止生成")

    if inputs:
        assets = work / "inputs"
        assets.mkdir()
        for source in inputs:
            target = assets / source.name
            if not source.is_file() or target.exists():
                raise ValueError(f"素材必须是独立文件且文件名不能重复：{source}")
            shutil.copyfile(source, target)

    command = [
        codex, "--no-daemon", "exec", "--ephemeral", "-c", 'approval_policy="never"',
        "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", "--strict-config",
        "--disable", "memories", "--disable", "apps", "--disable", "plugins",
        "--enable", "skip_host_skill_discovery", *profile,
    ]
    if model:
        command.extend(["--model", model])
    if effort:
        command.extend(["-c", f"model_reasoning_effort={json.dumps(effort)}"])
    return subprocess.run([*command, "-"], cwd=work, env=env, input=prompt).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="提示词名称、prompts/ 下的路径或 -（标准输入）")
    parser.add_argument("--model", help="本轮指定的 Codex 模型")
    parser.add_argument("--effort", help="本轮指定的推理强度")
    parser.add_argument("--input", type=Path, action="append", default=[], help="本轮明确提供的素材文件，可重复")
    args = parser.parse_args()
    try:
        name, prompt = read_prompt(args.source)
        case_root = Path.home() / "codex" / "prompt-runs" / name
        return run_case(prompt, case_root, args.model, args.effort, args.input)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
