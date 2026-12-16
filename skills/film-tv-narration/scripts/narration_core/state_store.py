#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib run-state persistence, handoff rendering, and series-profile manager.

Python 3.9+ compatible, zero third-party dependencies, zero `__file__` lookups.
Both Phase B and Stage 5 handoff prompts explicitly instruct fresh sessions to
read `skills/film-tv-narration/SKILL.md` first, load `<run_state.json>`, and
invoke `python3 <work_dir>/.narratoai/wt.pyz <subcmd>` (zero legacy references).
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .script_validator import _SUB_VIDEO_HDR_RE, read_text_auto_encoding
from .vf_parser import extract_hardcoded_subtitles

PROTECTED_PROFILE_BOOL_KEYS = frozenset(
    {
        "subtitle_mask_enabled",
        "subtitle_mask_all",
        "no_upscale",
        "subtitle_enabled",
        "auto_bottom_bar",
    }
)


def parse_kv_options(pairs: Sequence[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for raw in pairs or []:
        if "=" not in str(raw):
            continue
        k, v = str(raw).split("=", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        lv = v.lower()
        if lv == "true":
            out[k] = True
        elif lv == "false":
            out[k] = False
        else:
            try:
                out[k] = (
                    int(v)
                    if re.fullmatch(r"-?\d+", v)
                    else float(v)
                    if re.fullmatch(r"-?\d+\.\d+", v)
                    else v
                )
            except Exception:
                out[k] = v
    return out


def render_phase_b_handoff_md(state: Dict[str, Any], state_path: Path) -> str:
    work_dir = state.get("work_dir") or str(state_path.parent)
    raw_videos = state.get("videos") or []
    videos = [raw_videos] if isinstance(raw_videos, str) else list(raw_videos)
    videos_str = ", ".join(str(v) for v in videos) if videos else "<video_path>"
    profile_info = ""
    sp_path = state.get("series_profile") or ""
    if sp_path and Path(sp_path).exists():
        try:
            pdata = json.loads(Path(sp_path).read_text(encoding="utf-8"))
            ropts = pdata.get("render_options") or {}
            if ropts:
                profile_info = (
                    f"- **Series Profile Defaults**: engine=`{ropts.get('tts_engine', 'auto')}`, "
                    f"voice=`{ropts.get('voice_name', 'auto')}`, rate=`{ropts.get('voice_rate', 'auto')}`, "
                    f"subtitle_mask=`{ropts.get('subtitle_mask_enabled', 'unset')}`, "
                    f"quality=`{ropts.get('quality', '1080p')}`\n"
                )
        except Exception:
            pass

    vn_raw = str(state.get("visual_notes") or "").strip()
    vn_cand = Path(vn_raw).expanduser() if vn_raw else (Path(work_dir) / "visual_notes.md")
    vn_hardcoded: Optional[str] = None
    if vn_cand.exists():
        try:
            vn_hardcoded = extract_hardcoded_subtitles(vn_cand.read_text(encoding="utf-8"))
        except Exception:
            vn_hardcoded = None

    startup_lines = [
        "请先阅读 skills/film-tv-narration/SKILL.md，再继续执行影视解说工作流 Phase B（Stage 4 剪辑匹配/视觉核验 + Stage 5 渲染与 QA）。",
        f"请直接加载状态文件：{state_path}",
        f"工作目录：{work_dir}",
        f"原片视频：{videos_str}",
        f"已确认文案：{state.get('narration_copy', '<narration_copy.txt>')}",
        f"合并字幕：{state.get('combined_subtitles', '<combined_subtitles.txt>')}",
        f"硬排除区间：{state.get('exclude_ranges', '无')}",
    ]
    if state.get("ost_ratio"):
        startup_lines.append(f"原声占比目标：{state['ost_ratio']}")
    if state.get("quality"):
        startup_lines.append(f"输出画质：{state['quality']}")
    if state.get("voice_summary"):
        startup_lines.append(f"配音音色方案：{state['voice_summary']}")
    if state.get("render_notes"):
        startup_lines.append(f"渲染备注：{state['render_notes']}")
    if vn_hardcoded == "yes":
        startup_lines.append(
            "原片硬字幕提示：visual_notes.md 检测到原片含硬字幕（默认不遮罩原字幕，仅在用户明确要求时传 --subtitle-mask）"
        )
    startup_lines.append(
        f"纯文本/JSON 子命令优先使用沙箱内零审批工具 python3 {work_dir}/.narratoai/wt.pyz <subcmd>，重型媒体/网络命令统一使用裸前缀 film-narration <subcmd>。"
    )

    lines = [
        "# Phase B (Stage 4–5) Fresh-Session Handoff",
        "",
        "## Copy-Ready Startup Prompt",
        "```text",
        *startup_lines,
        "```",
        "",
        "## Key Artifacts",
        f"- **Phase**: `{state.get('phase', 'phase_a_complete')}`",
        f"- **Run State**: `{state_path}`",
        f"- **Work Dir**: `{work_dir}`",
        f"- **Videos**: `{videos_str}`",
        f"- **Combined Subtitles**: `{state.get('combined_subtitles', '')}`",
        f"- **Plot Analysis**: `{state.get('plot_analysis', '')}`",
        f"- **Packaging**: `{state.get('packaging', '')}`",
        f"- **Narration Copy**: `{state.get('narration_copy', '')}`",
        f"- **Visual Notes**: `{state.get('visual_notes', '')}`",
        f"- **Scene Cuts**: `{state.get('scene_cuts', '')}`",
        f"- **Exclude Ranges**: `{state.get('exclude_ranges', '')}`",
        f"- **Series Profile**: `{sp_path}`",
    ]
    if state.get("ost_ratio"):
        lines.append(f"- **OST Ratio**: `{state['ost_ratio']}`")
    if state.get("quality"):
        lines.append(f"- **Quality**: `{state['quality']}`")
    if state.get("voice_summary"):
        lines.append(f"- **Voice Summary**: `{state['voice_summary']}`")
    if state.get("render_notes"):
        lines.append(f"- **Render Notes**: `{state['render_notes']}`")
    if vn_hardcoded == "yes":
        lines.append(
            "- **Hardcoded Subtitles Note**: `visual_notes.md` reports `Hardcoded Subtitles: yes` (默认不遮罩原字幕，仅在用户明确要求时传 `--subtitle-mask`)."
        )
    if profile_info:
        lines.append(profile_info.rstrip("\n"))
    return "\n".join(lines) + "\n"


def render_stage5_handoff_md(state: Dict[str, Any], state_path: Path) -> str:
    work_dir = state.get("work_dir") or str(state_path.parent)
    raw_videos = state.get("videos") or []
    videos = [raw_videos] if isinstance(raw_videos, str) else list(raw_videos)
    videos_str = ", ".join(str(v) for v in videos) if videos else "<video_path>"
    script_validated = state.get("script_validated") or str(Path(work_dir) / "script_validated.json")
    visual_verification = state.get("visual_verification") or str(
        Path(work_dir) / "visual_verification.md"
    )
    sp_path = state.get("series_profile") or ""

    startup_lines = [
        "请先阅读 skills/film-tv-narration/SKILL.md，再继续执行影视解说工作流 Stage 5（最终渲染与 Render QA）。",
        f"请直接加载状态文件：{state_path}",
        f"工作目录：{work_dir}",
        f"原片视频：{videos_str}",
        f"已核验脚本：{script_validated}",
        f"视觉核验报告：{visual_verification}",
    ]
    if sp_path:
        startup_lines.append(f"剧集配置：{sp_path}")
    if state.get("quality"):
        startup_lines.append(f"输出画质：{state['quality']}")
    if state.get("voice_summary"):
        startup_lines.append(f"配音音色方案：{state['voice_summary']}")
    if state.get("render_notes"):
        startup_lines.append(f"渲染备注：{state['render_notes']}")
    startup_lines.append(
        f"纯文本/JSON 子命令使用 python3 {work_dir}/.narratoai/wt.pyz <subcmd>，最终渲染与 QA 使用裸前缀 film-narration <subcmd>。"
    )

    lines = [
        "# Stage 5 (Render & QA) Fresh-Session Handoff",
        "",
        "## Copy-Ready Startup Prompt",
        "```text",
        *startup_lines,
        "```",
        "",
        "## Key Artifacts",
        f"- **Phase**: `{state.get('phase', 'phase_b_stage4_complete')}`",
        f"- **Run State**: `{state_path}`",
        f"- **Work Dir**: `{work_dir}`",
        f"- **Videos**: `{videos_str}`",
        f"- **Script Validated**: `{script_validated}`",
        f"- **Visual Verification**: `{visual_verification}`",
        f"- **Series Profile**: `{sp_path}`",
    ]
    if state.get("quality"):
        lines.append(f"- **Quality**: `{state['quality']}`")
    if state.get("voice_summary"):
        lines.append(f"- **Voice Summary**: `{state['voice_summary']}`")
    if state.get("render_notes"):
        lines.append(f"- **Render Notes**: `{state['render_notes']}`")
    return "\n".join(lines) + "\n"


def count_expected_videos_from_workspace(
    state: Dict[str, Any], handoff_dir: Path
) -> Tuple[int, str]:
    sub_raw = str(state.get("combined_subtitles") or "").strip()
    sub_cand = Path(sub_raw).expanduser() if sub_raw else (handoff_dir / "combined_subtitles.txt")
    if sub_cand.exists() and sub_cand.is_file():
        try:
            sub_txt = read_text_auto_encoding(sub_cand)
            vids: Set[int] = set()
            for ln in sub_txt.splitlines():
                mv = _SUB_VIDEO_HDR_RE.match(ln.strip())
                if mv:
                    vids.add(int(mv.group(1)))
            if vids:
                return len(vids), sub_cand.name
        except Exception:
            pass
    prep_cand = handoff_dir / "stage1_prep_manifest.json"
    if prep_cand.exists() and prep_cand.is_file():
        try:
            mdata = json.loads(prep_cand.read_text(encoding="utf-8"))
            if isinstance(mdata, dict):
                vlist = mdata.get("videos")
                if isinstance(vlist, list) and vlist:
                    return len(vlist), prep_cand.name
                vcnt = int(mdata.get("video_count") or 0)
                if vcnt > 0:
                    return vcnt, prep_cand.name
        except Exception:
            pass
    return 0, ""


def cmd_run_state(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    state_path = Path(args.path).expanduser().resolve()
    if args.action == "show":
        if not state_path.exists():
            emit_fn({"status": "ok", "path": str(state_path), "exists": False, "state": {}}, 0)
            return
        data = json.loads(state_path.read_text(encoding="utf-8"))
        base_dir = Path(data.get("work_dir") or state_path.parent)
        handoff_p = base_dir / "phase_b_handoff.md"
        stage5_p = base_dir / "stage5_handoff.md"
        out: Dict[str, Any] = {
            "status": "ok",
            "path": str(state_path),
            "exists": True,
            "state": data,
        }
        if handoff_p.exists():
            out["handoff_path"] = str(handoff_p)
        if stage5_p.exists():
            out["stage5_handoff_path"] = str(stage5_p)
        emit_fn(out, 0)
        return

    state: Dict[str, Any] = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    if getattr(args, "phase", ""):
        state["phase"] = args.phase
    if getattr(args, "work_dir", ""):
        state["work_dir"] = str(Path(args.work_dir).expanduser().resolve())
    raw_video_args: List[str] = []
    for v in getattr(args, "video", None) or []:
        if v:
            raw_video_args.append(str(v))
    for v in getattr(args, "videos", None) or []:
        if not v:
            continue
        vs = str(v).strip()
        if "," in vs and not Path(vs).expanduser().exists():
            raw_video_args.extend(p.strip() for p in vs.split(",") if p.strip())
        elif vs:
            raw_video_args.append(vs)
    if raw_video_args:
        state["videos"] = [str(Path(v).expanduser().resolve()) for v in raw_video_args]
    if getattr(args, "subtitles", ""):
        state["combined_subtitles"] = str(Path(args.subtitles).expanduser().resolve())
    if getattr(args, "plot_analysis", ""):
        state["plot_analysis"] = str(Path(args.plot_analysis).expanduser().resolve())
    if getattr(args, "packaging", ""):
        state["packaging"] = str(Path(args.packaging).expanduser().resolve())
    if getattr(args, "narration_copy", ""):
        state["narration_copy"] = str(Path(args.narration_copy).expanduser().resolve())
    if getattr(args, "visual_notes", ""):
        state["visual_notes"] = str(Path(args.visual_notes).expanduser().resolve())
    if getattr(args, "scene_cuts", ""):
        state["scene_cuts"] = str(Path(args.scene_cuts).expanduser().resolve())
    if getattr(args, "exclude_ranges", ""):
        state["exclude_ranges"] = args.exclude_ranges
    if getattr(args, "series_profile", ""):
        state["series_profile"] = str(Path(args.series_profile).expanduser().resolve())
    if getattr(args, "script_validated", ""):
        state["script_validated"] = str(Path(args.script_validated).expanduser().resolve())
    if getattr(args, "visual_verification", ""):
        state["visual_verification"] = str(Path(args.visual_verification).expanduser().resolve())
    if getattr(args, "ost_ratio", ""):
        state["ost_ratio"] = args.ost_ratio
    if getattr(args, "quality", ""):
        state["quality"] = args.quality
    if getattr(args, "render_notes", ""):
        state["render_notes"] = args.render_notes
    if getattr(args, "voice_summary", ""):
        state["voice_summary"] = args.voice_summary
    kv_opts = parse_kv_options(getattr(args, "set_kv", None) or [])
    if "videos" in kv_opts and isinstance(kv_opts["videos"], str):
        v_raw = kv_opts["videos"].strip()
        parsed_vlist: Optional[List[str]] = None
        if v_raw.startswith("["):
            try:
                loaded_v = json.loads(v_raw)
                if isinstance(loaded_v, list):
                    parsed_vlist = [str(x).strip() for x in loaded_v if str(x).strip()]
            except Exception:
                parsed_vlist = None
        if parsed_vlist is None:
            if "," in v_raw and not Path(v_raw).expanduser().exists():
                parsed_vlist = [p.strip() for p in v_raw.split(",") if p.strip()]
            elif v_raw:
                parsed_vlist = [v_raw]
            else:
                parsed_vlist = []
        kv_opts["videos"] = parsed_vlist
    state.update(kv_opts)

    handoff_dir = Path(state.get("work_dir") or state_path.parent).expanduser().resolve()
    expected_vids, expected_src = count_expected_videos_from_workspace(state, handoff_dir)
    actual_vids = len(state.get("videos") or [])
    video_count_warning = ""
    if expected_vids > 1 and actual_vids > 0 and actual_vids < expected_vids:
        msg = (
            f"RUN_STATE_VIDEO_COUNT_MISMATCH: {expected_src} declares {expected_vids} videos, "
            f"but run_state has only {actual_vids} video(s). Pass all videos via --videos v1 v2 ... "
            "or pass --allow-partial-videos to override."
        )
        if not bool(getattr(args, "allow_partial_videos", False)):
            emit_fn(
                {
                    "status": "error",
                    "code": "RUN_STATE_VIDEO_COUNT_MISMATCH",
                    "expected_videos": expected_vids,
                    "actual_videos": actual_vids,
                    "source": expected_src,
                    "message": msg,
                },
                1,
            )
            return
        video_count_warning = msg

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    handoff_dir.mkdir(parents=True, exist_ok=True)
    handoff_path = handoff_dir / "phase_b_handoff.md"
    handoff_path.write_text(render_phase_b_handoff_md(state, state_path), encoding="utf-8")

    out_payload: Dict[str, Any] = {
        "status": "ok",
        "path": str(state_path),
        "handoff_path": str(handoff_path),
        "state": state,
    }
    if state.get("phase") == "phase_b_stage4_complete" or bool(state.get("script_validated")):
        stage5_path = handoff_dir / "stage5_handoff.md"
        stage5_path.write_text(render_stage5_handoff_md(state, state_path), encoding="utf-8")
        out_payload["stage5_handoff_path"] = str(stage5_path)
    if video_count_warning:
        out_payload["warning"] = video_count_warning
    emit_fn(out_payload, 0)


def safe_merge_series_profile(
    existing: Dict[str, Any],
    incoming_ropts: Optional[Dict[str, Any]] = None,
    *,
    explicit_bool_keys: Sequence[str] = (),
    episode_label: str = "",
) -> Dict[str, Any]:
    merged = dict(existing or {})
    cur_ropts = dict(merged.get("render_options") or {})
    explicit_set = set(explicit_bool_keys or ())
    incoming = dict(incoming_ropts or {})
    for k, v in incoming.items():
        if v is None:
            continue
        if k in PROTECTED_PROFILE_BOOL_KEYS and k in cur_ropts and k not in explicit_set:
            if (
                k == "subtitle_mask_enabled"
                and v is True
                and incoming.get("subtitle_mask_auto_enabled") is True
            ):
                cur_ropts[k] = True
            continue
        cur_ropts[k] = v
    if cur_ropts:
        merged["render_options"] = cur_ropts
    if episode_label:
        merged["updated_by_episode"] = str(episode_label)
    return merged


def cmd_series_profile(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    prof_path = Path(args.path).expanduser().resolve()
    if args.action == "show":
        if not prof_path.exists():
            emit_fn({"status": "ok", "path": str(prof_path), "exists": False, "profile": {}}, 0)
            return
        emit_fn(
            {
                "status": "ok",
                "path": str(prof_path),
                "exists": True,
                "profile": json.loads(prof_path.read_text(encoding="utf-8")),
            },
            0,
        )
        return

    existing: Dict[str, Any] = {}
    if prof_path.exists():
        try:
            existing = json.loads(prof_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    if getattr(args, "from_manifest", ""):
        mp = Path(args.from_manifest).expanduser().resolve()
        if not mp.exists():
            emit_fn({"status": "error", "message": f"Manifest not found: {args.from_manifest}"}, 1)
            return
        mdata = json.loads(mp.read_text(encoding="utf-8"))
        ropts = mdata.get("render_options") or {}
        if ropts:
            manifest_explicit = (
                ["subtitle_mask_enabled"] if bool(ropts.get("subtitle_mask_explicit", False)) else []
            )
            existing = safe_merge_series_profile(
                existing,
                ropts,
                explicit_bool_keys=manifest_explicit,
                episode_label=getattr(args, "episode", "") or mp.parent.name,
            )
        if mdata.get("summary"):
            existing["last_episode_summary"] = mdata["summary"]
    cli_mask = getattr(args, "subtitle_mask", None)
    mask_ropts: Dict[str, Any] = {}
    mask_explicit_keys: List[str] = []
    if cli_mask is not None:
        mask_ropts["subtitle_mask_enabled"] = bool(cli_mask)
        mask_explicit_keys.append("subtitle_mask_enabled")
    if getattr(args, "subtitle_mask_y", None) is not None:
        mask_ropts["subtitle_mask_y"] = float(args.subtitle_mask_y)
    if getattr(args, "subtitle_mask_height", None) is not None:
        mask_ropts["subtitle_mask_height"] = float(args.subtitle_mask_height)
    if getattr(args, "subtitle_mask_blur", None) is not None:
        mask_ropts["subtitle_mask_blur"] = int(args.subtitle_mask_blur)
    if getattr(args, "subtitle_mask_all", None) is not None:
        mask_ropts["subtitle_mask_all"] = bool(args.subtitle_mask_all)
        mask_explicit_keys.append("subtitle_mask_all")
    if mask_ropts:
        existing = safe_merge_series_profile(
            existing,
            mask_ropts,
            explicit_bool_keys=mask_explicit_keys,
            episode_label=getattr(args, "episode", "") or "",
        )
    for k, v in parse_kv_options(getattr(args, "set_kv", None) or []).items():
        if k.startswith("render_options."):
            existing.setdefault("render_options", {})[k.split(".", 1)[1]] = v
        else:
            existing[k] = v
    if getattr(args, "episode", ""):
        existing["updated_by_episode"] = args.episode
    prof_path.parent.mkdir(parents=True, exist_ok=True)
    prof_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    emit_fn({"status": "ok", "path": str(prof_path), "profile": existing}, 0)
