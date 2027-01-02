"""Autonomous Builder Engine: turns ideas into working multi-file projects."""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Dict, List, Optional

from core.llm_clients import LLMRouter
from core.safety import is_path_within, validate_generated_code


def _slugify(text: str) -> str:
    words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    stop = {"banao", "banado", "ek", "mere", "liye", "build", "create", "generate", "make", "a", "an", "the", "me", "for"}
    kept = [w for w in words if w not in stop][:4]
    return "_".join(kept) or "jarvis_project"


def _starter_website_html(title: str) -> str:
    return (
        "<!DOCTYPE html>\n<html lang='en'>\n<head>\n"
        "<meta charset='UTF-8' />\n<meta name='viewport' content='width=device-width, initial-scale=1.0' />\n"
        f"<title>{title}</title>\n<style>"
        "*{box-sizing:border-box;margin:0;padding:0;font-family:system-ui,-apple-system,sans-serif;}"
        "body{min-height:100vh;background:radial-gradient(circle at top,#0f172a,#020617);color:#e2e8f0;display:grid;place-items:center;padding:24px;}"
        ".card{max-width:720px;width:100%;background:rgba(15,23,42,.85);border:1px solid rgba(56,189,248,.35);border-radius:20px;padding:40px;box-shadow:0 25px 60px rgba(0,0,0,.45);}"
        "h1{font-size:2.2rem;color:#38bdf8;margin-bottom:12px;}p{color:#94a3b8;line-height:1.65;margin-bottom:24px;}"
        ".btn{background:linear-gradient(135deg,#0ea5e9,#6366f1);color:#fff;border:none;border-radius:10px;padding:12px 24px;font-weight:600;cursor:pointer;}"
        "#status{margin-top:18px;color:#34d399;font-weight:500;}</style>\n</head>\n<body>\n"
        f"<main class='card'><h1>{title}</h1>"
        "<p>Generated automatically by JARVIS v5.9.1 Autonomous Builder. Customize sections or ask JARVIS to upgrade it anytime.</p>"
        "<button class='btn' id='actionBtn'>Test Interactive Action</button><div id='status'></div></main>\n"
        "<script>let c=0;document.getElementById('actionBtn').addEventListener('click',()=>{c++;"
        "document.getElementById('status').textContent='Interactive check passed ('+c+')';});</script>\n</body>\n</html>\n"
    )


def _starter_game_html(title: str) -> str:
    return (
        "<!DOCTYPE html>\n<html lang='en'>\n<head>\n<meta charset='UTF-8' />\n"
        f"<title>{title} - Neon Runner</title>\n<style>"
        "body{margin:0;background:#020617;color:#e2e8f0;font-family:system-ui,sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;height:100vh;overflow:hidden;}"
        "canvas{border:2px solid #38bdf8;border-radius:12px;box-shadow:0 0 30px rgba(56,189,248,.35);background:#0b1120;}"
        ".hud{margin-bottom:10px;font-size:1rem;color:#38bdf8;}</style>\n</head>\n<body>\n"
        "<div class='hud'>Score: <span id='score'>0</span> | Move: Arrow Keys / A-D | Space: Restart</div>\n"
        "<canvas id='game' width='480' height='560'></canvas>\n<script>"
        "const canvas=document.getElementById('game'),ctx=canvas.getContext('2d');"
        "let player,obstacles,score,alive,speed;const keys={};"
        "addEventListener('keydown',e=>{keys[e.code]=true;if(!alive&&e.code==='Space')reset();});"
        "addEventListener('keyup',e=>keys[e.code]=false);"
        "function reset(){player={x:220,y:490,w:40,h:40};obstacles=[];score=0;alive=true;speed=3.5;}reset();"
        "function loop(){ctx.fillStyle='#0b1120';ctx.fillRect(0,0,canvas.width,canvas.height);"
        "if(alive){if((keys.ArrowLeft||keys.KeyA)&&player.x>0)player.x-=6;"
        "if((keys.ArrowRight||keys.KeyD)&&player.x<canvas.width-player.w)player.x+=6;"
        "if(Math.random()<0.04)obstacles.push({x:Math.random()*(canvas.width-36),y:-36,w:36,h:36});"
        "speed+=0.0015;score+=1;document.getElementById('score').textContent=Math.floor(score/10);}"
        "ctx.fillStyle='#38bdf8';ctx.fillRect(player.x,player.y,player.w,player.h);"
        "ctx.fillStyle='#f43f5e';obstacles.forEach(o=>{if(alive)o.y+=speed;ctx.fillRect(o.x,o.y,o.w,o.h);"
        "if(alive&&o.x<player.x+player.w&&o.x+o.w>player.x&&o.y<player.y+player.h&&o.y+o.h>player.y)alive=false;});"
        "obstacles=obstacles.filter(o=>o.y<canvas.height+50);"
        "if(!alive){ctx.fillStyle='rgba(2,6,23,.75)';ctx.fillRect(0,0,canvas.width,canvas.height);"
        "ctx.fillStyle='#e2e8f0';ctx.font='bold 28px system-ui';ctx.textAlign='center';"
        "ctx.fillText('GAME OVER',canvas.width/2,canvas.height/2-12);"
        "ctx.font='16px system-ui';ctx.fillText('Press Space to play again',canvas.width/2,canvas.height/2+22);}"
        "requestAnimationFrame(loop);}loop();</script>\n</body>\n</html>\n"
    )


def _starter_python_tool(title: str, request: str) -> str:
    return (
        f"# Auto-generated tool: {title}\n"
        f"# Request: {request}\n"
        "from __future__ import annotations\n\n"
        "import json\nimport sys\n\n\n"
        "def run(input_value: str = 'world') -> dict:\n"
        f"    return {{'ok': True, 'title': {title!r}, 'message': f'Hello from {title}, {{input_value}}!'}}\n\n\n"
        "if __name__ == '__main__':\n"
        "    arg = sys.argv[1] if len(sys.argv) > 1 else 'world'\n"
        "    print(json.dumps(run(arg), indent=2))\n"
    )


class AutonomousBuilder:
    def __init__(self, workspace_dir: Path, llm: LLMRouter):
        self.workspace_dir = Path(workspace_dir)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.llm = llm

    def build_project(self, request: str, open_preview: bool = False) -> Dict[str, object]:
        slug = _slugify(request)
        proj_dir = (self.workspace_dir / slug).resolve()
        if not is_path_within(proj_dir, self.workspace_dir):
            return {"ok": False, "error": "Invalid project directory"}
        proj_dir.mkdir(parents=True, exist_ok=True)

        low = request.lower()
        raw_title = slug.replace("_", " ").title()
        title = html.escape(raw_title)
        created_files: List[str] = []

        generated_map: Optional[Dict[str, str]] = None
        prompt = (
            f"Create a minimal complete working project for: {request}\n"
            "Return ONLY a strict JSON object mapping relative filenames to file contents.\n"
            "Max 4 small files. Zero placeholders."
        )
        resp = self.llm.generate(
            prompt,
            system="You are JARVIS Autonomous Builder. Output valid JSON object only.",
            tier="pro",
            use_cache=False,
            max_tokens=3000,
        )
        if resp.provider != "offline":
            m = re.search(r"\{.*\}", resp.text, flags=re.DOTALL)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, dict) and parsed:
                        generated_map = {
                            str(k): str(v) for k, v in parsed.items() if isinstance(k, str) and isinstance(v, str)
                        }
                except json.JSONDecodeError:
                    generated_map = None

        used_template = generated_map is None
        if not generated_map:
            if "game" in low or "3d" in low:
                generated_map = {
                    "index.html": _starter_game_html(title),
                    "README.md": f"# {raw_title}\n\nOpen index.html in any browser to play.\n",
                }
            elif any(w in low for w in ("python", "script", "tool", "bot", "automation")):
                generated_map = {
                    "tool.py": _starter_python_tool(raw_title, request),
                    "README.md": f"# {raw_title}\n\nRun: python tool.py\n",
                }
            else:
                generated_map = {
                    "index.html": _starter_website_html(title),
                    "README.md": f"# {raw_title}\n\nOpen index.html in any browser.\n",
                }

        staged: List[tuple[str, Path, str]] = []
        for rel_name, content in generated_map.items():
            safe_rel = Path(rel_name.replace("\\", "/")).as_posix().lstrip("/")
            if not safe_rel or safe_rel == "." or ".." in safe_rel.split("/") or ":" in safe_rel:
                continue
            dest = (proj_dir / safe_rel).resolve()
            if dest == proj_dir or not is_path_within(dest, proj_dir):
                continue
            if dest.suffix == ".py":
                verdict = validate_generated_code(content)
                if not verdict.allowed:
                    return {"ok": False, "error": f"Safety check blocked {safe_rel}: {'; '.join(verdict.reasons)}"}
            staged.append((safe_rel, dest, content))

        if not staged:
            return {"ok": False, "error": "No valid safe files produced for project."}

        for safe_rel, dest, content in staged:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            created_files.append(safe_rel)

            if dest.suffix == ".py":
                comp = subprocess.run(
                    [sys.executable, "-m", "py_compile", str(dest)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                    creationflags=0x08000000 if os.name == "nt" else 0,
                )
                if comp.returncode != 0:
                    for _sr, d_written, _ct in staged:
                        if d_written.exists():
                            d_written.unlink(missing_ok=True)
                    return {"ok": False, "error": f"Syntax error in {safe_rel}: {comp.stderr.strip()}"}

        preview_path = proj_dir / "index.html"
        if open_preview and preview_path.exists():
            webbrowser.open(preview_path.as_uri())

        return {
            "ok": True,
            "project_dir": str(proj_dir),
            "files": created_files,
            "preview": str(preview_path) if preview_path.exists() else "",
            "provider": "offline-template" if used_template else resp.provider,
            "output": f"Project '{title}' built with {len(created_files)} file(s) at {proj_dir}",
        }
