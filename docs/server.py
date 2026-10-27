"""
CecioClaw Interactive Documentation Server.

Un server di documentazione interattivo e dinamico a tempo di esecuzione.
- Nessuna documentazione o file HTML statico pre-generato.
- Rilevamento dinamico al 100% dal filesystem e dai docstring del codice Python (via AST).
- Sempre aggiornato in tempo reale: ogni modifica ai file si riflette immediatamente al reload.
- Ricerca istantanea full-text, visualizzazione Markdown con diagrammi Mermaid,
  ispezione API delle classi/funzioni Python e cataloghi interattivi per Tools e Agenti.
"""

import ast
import datetime
import html
import json
import logging
import os
from pathlib import Path
import re
import socket
import socketserver
import sys
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple, Union

# Progetto CecioClaw root directory
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Directory ed estensioni da escludere dalla scansione dinamica
EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    ".backups",
    ".idea",
    ".vscode",
    "venv",
    ".venv",
    "node_modules",
}

EXCLUDED_FILES = {
    "timers.json",
    ".gitignore",
}

# Assicura supporto UTF-8 su console Windows
if sys.platform == "win32":
    try:
        if sys.stdout and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr and hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Configurazione logger
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("cecioclaw.docs")



class ASTDocumentationInspector:
    """Ispeziona dinamicamente moduli Python tramite Abstract Syntax Tree (AST)

    senza eseguire codice, estraendo docstrings, classi, metodi e firme.
    """

    @staticmethod
    def _parse_signature(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> Dict[str, Any]:
        """Estrae gli argomenti, i default e i type hints di una funzione."""
        args_info = []
        pos_args = node.args.args
        defaults = node.args.defaults
        num_defaults = len(defaults)
        first_default_idx = len(pos_args) - num_defaults

        for idx, arg in enumerate(pos_args):
            arg_name = arg.arg
            type_annotation = ast.unparse(arg.annotation) if arg.annotation else None
            default_val = None
            if idx >= first_default_idx:
                def_node = defaults[idx - first_default_idx]
                default_val = ast.unparse(def_node)
            args_info.append({
                "name": arg_name,
                "type": type_annotation,
                "default": default_val,
            })

        # *args
        if node.args.vararg:
            args_info.append({
                "name": f"*{node.args.vararg.arg}",
                "type": ast.unparse(node.args.vararg.annotation) if node.args.vararg.annotation else None,
                "default": None,
            })

        # keyword-only args
        kwonly_args = node.args.kwonlyargs
        kw_defaults = node.args.kw_defaults
        for arg, def_node in zip(kwonly_args, kw_defaults):
            arg_name = arg.arg
            type_annotation = ast.unparse(arg.annotation) if arg.annotation else None
            default_val = ast.unparse(def_node) if def_node else None
            args_info.append({
                "name": arg_name,
                "type": type_annotation,
                "default": default_val,
            })

        # **kwargs
        if node.args.kwarg:
            args_info.append({
                "name": f"**{node.args.kwarg.arg}",
                "type": ast.unparse(node.args.kwarg.annotation) if node.args.kwarg.annotation else None,
                "default": None,
            })

        return_annotation = ast.unparse(node.returns) if node.returns else None

        return {
            "name": node.name,
            "is_async": isinstance(node, ast.AsyncFunctionDef),
            "args": args_info,
            "return_type": return_annotation,
            "docstring": ast.get_docstring(node) or "",
            "line_start": node.lineno,
            "line_end": getattr(node, "end_lineno", node.lineno),
        }

    @classmethod
    def inspect_file(cls, file_path: Path) -> Dict[str, Any]:
        """Analizza un singolo file Python via AST estraendo l'intera struttura API."""
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=file_path.name)
        except Exception as e:
            return {
                "error": f"Errore nel parsing AST: {e}",
                "module_doc": "",
                "classes": [],
                "functions": [],
                "constants": [],
            }

        module_doc = ast.get_docstring(tree) or ""
        classes = []
        functions = []
        constants = []

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                cls_doc = ast.get_docstring(node) or ""
                bases = [ast.unparse(b) for b in node.bases]
                methods = []
                class_attributes = []

                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        methods.append(cls._parse_signature(item))
                    elif isinstance(item, ast.Assign):
                        for target in item.targets:
                            if isinstance(target, ast.Name):
                                val_str = ast.unparse(item.value) if item.value else ""
                                class_attributes.append({"name": target.id, "value": val_str[:120]})
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        val_str = ast.unparse(item.value) if item.value else ""
                        ann_str = ast.unparse(item.annotation) if item.annotation else ""
                        class_attributes.append({
                            "name": item.target.id,
                            "type": ann_str,
                            "value": val_str[:120],
                        })

                classes.append({
                    "name": node.name,
                    "bases": bases,
                    "docstring": cls_doc,
                    "attributes": class_attributes,
                    "methods": methods,
                    "line_start": node.lineno,
                    "line_end": getattr(node, "end_lineno", node.lineno),
                })

            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(cls._parse_signature(node))

            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        val_str = ast.unparse(node.value) if node.value else ""
                        constants.append({"name": target.id, "value": val_str[:80]})

        return {
            "module_doc": module_doc,
            "classes": classes,
            "functions": functions,
            "constants": constants,
            "line_count": len(source.splitlines()),
        }


class ProjectScanner:
    """Scansiona dinamicamente a runtime i file e i moduli del progetto."""

    def __init__(self, root: Path):
        self.root = root

    def get_stats(self) -> Dict[str, Any]:
        """Calcola statistiche live del progetto senza mai memorizzarle su disco."""
        docs_count = 0
        py_count = 0
        tools_count = 0
        agents_count = 0
        total_py_lines = 0

        # Scansione documenti
        if (self.root / "README.md").exists():
            docs_count += 1
        docs_dir = self.root / "docs"
        if docs_dir.exists():
            for p in docs_dir.rglob("*.md"):
                docs_count += 1

        # Scansione tools
        tools_dir = self.root / "tools"
        if tools_dir.exists():
            for p in tools_dir.iterdir():
                if p.is_dir() and not p.name.startswith(".") and (p / "tool.py").exists():
                    tools_count += 1

        # Scansione agenti
        agents_dir = self.root / "agents"
        if agents_dir.exists():
            for p in agents_dir.iterdir():
                if p.is_dir() and not p.name.startswith("."):
                    agents_count += 1

        # Scansione python core
        core_dir = self.root / "core"
        if core_dir.exists():
            for p in core_dir.rglob("*.py"):
                if "__pycache__" not in p.parts:
                    py_count += 1
                    try:
                        total_py_lines += len(p.read_text(encoding="utf-8", errors="ignore").splitlines())
                    except Exception:
                        pass

        return {
            "docs_count": docs_count,
            "tools_count": tools_count,
            "agents_count": agents_count,
            "core_modules_count": py_count,
            "total_py_lines": total_py_lines,
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def get_tree(self) -> Dict[str, Any]:
        """Costruisce al volo l'albero gerarchico della documentazione e del codice."""
        tree: Dict[str, Any] = {
            "guides": [],
            "plans": [],
            "agents": [],
            "tools": [],
            "core": [],
            "configs": [],
            "workspace": [],
        }

        # 1. Guide & Readme
        if (self.root / "README.md").exists():
            tree["guides"].append({
                "title": "Panoramica Progetto (README)",
                "path": "README.md",
                "badge": "Root",
                "type": "markdown",
            })

        conceptual_dir = self.root / "docs" / "conceptual_twin"
        if conceptual_dir.exists():
            for p in sorted(conceptual_dir.rglob("*.md")):
                tree["guides"].append({
                    "title": f"Concetti: {p.stem}",
                    "path": p.relative_to(self.root).as_posix(),
                    "badge": "Concetto",
                    "type": "markdown",
                })

        lmstudio_dir = self.root / "docs" / "lmstudio"
        if lmstudio_dir.exists():
            for p in sorted(lmstudio_dir.rglob("*.md")):
                tree["guides"].append({
                    "title": f"LM Studio: {p.stem}",
                    "path": p.relative_to(self.root).as_posix(),
                    "badge": "Setup",
                    "type": "markdown",
                })

        # 2. Piani e Milestone
        plans_dir = self.root / "docs" / "plans"
        if plans_dir.exists():
            # Master plan
            master_plan = plans_dir / "master_plan.md"
            if master_plan.exists():
                tree["plans"].append({
                    "title": "Master Plan Architetturale",
                    "path": master_plan.relative_to(self.root).as_posix(),
                    "badge": "Master",
                    "type": "markdown",
                })

            # Milestones directories
            for milestone_folder in sorted(plans_dir.iterdir()):
                if milestone_folder.is_dir() and milestone_folder.name.startswith("milestone_"):
                    m_name = milestone_folder.name.replace("_", " ").title()
                    m_items = []
                    for doc_file in sorted(milestone_folder.glob("*.md")):
                        is_walkthrough = doc_file.name.startswith("walkthrough_")
                        clean_title = doc_file.stem
                        if is_walkthrough:
                            clean_title = "Walkthrough: " + clean_title.replace("walkthrough_", "")
                        m_items.append({
                            "title": clean_title,
                            "path": doc_file.relative_to(self.root).as_posix(),
                            "badge": "Walkthrough" if is_walkthrough else "Spec",
                            "type": "markdown",
                        })
                    if m_items:
                        tree["plans"].append({
                            "group": m_name,
                            "items": m_items,
                        })

        # 3. Agenti
        agents_dir = self.root / "agents"
        if agents_dir.exists():
            for agent_folder in sorted(agents_dir.iterdir()):
                if agent_folder.is_dir() and not agent_folder.name.startswith("."):
                    docs = []
                    for f in sorted(agent_folder.glob("*.md")):
                        docs.append({
                            "title": f.name,
                            "path": f.relative_to(self.root).as_posix(),
                            "type": "markdown",
                        })
                    tree["agents"].append({
                        "name": agent_folder.name,
                        "path": agent_folder.relative_to(self.root).as_posix(),
                        "docs": docs,
                    })

        # 4. Tools
        tools_dir = self.root / "tools"
        if tools_dir.exists():
            for tool_folder in sorted(tools_dir.iterdir()):
                if tool_folder.is_dir() and not tool_folder.name.startswith("."):
                    tool_py = tool_folder / "tool.py"
                    readme = tool_folder / "README.md"
                    tree["tools"].append({
                        "name": tool_folder.name,
                        "path": tool_folder.relative_to(self.root).as_posix(),
                        "has_py": tool_py.exists(),
                        "py_path": tool_py.relative_to(self.root).as_posix() if tool_py.exists() else None,
                        "has_readme": readme.exists(),
                        "readme_path": readme.relative_to(self.root).as_posix() if readme.exists() else None,
                    })

        # 5. Core Modules (Python Packages)
        core_dir = self.root / "core"
        if core_dir.exists():
            for pkg in sorted(core_dir.iterdir()):
                if pkg.is_dir() and not pkg.name.startswith(".") and pkg.name != "__pycache__":
                    modules = []
                    for py_file in sorted(pkg.glob("*.py")):
                        if py_file.name == "__pycache__":
                            continue
                        modules.append({
                            "title": py_file.name,
                            "path": py_file.relative_to(self.root).as_posix(),
                            "is_init": py_file.name == "__init__.py",
                            "type": "python",
                        })
                    if modules:
                        tree["core"].append({
                            "package": f"core.{pkg.name}",
                            "path": pkg.relative_to(self.root).as_posix(),
                            "modules": modules,
                        })

        # 6. Configurazioni & Template
        for cfg in ["config_template.yaml", "routines_template.yaml", "heartbeat_template.yaml", "pytest.ini"]:
            p = self.root / cfg
            if p.exists():
                tree["configs"].append({
                    "title": cfg,
                    "path": cfg,
                    "badge": "Template / Conf",
                    "type": "yaml" if cfg.endswith(".yaml") else "text",
                })

        # 7. Workspace Context
        ws_dir = self.root / "main_workspace"
        if ws_dir.exists():
            for p in sorted(ws_dir.rglob("*.md")):
                tree["workspace"].append({
                    "title": p.name,
                    "path": p.relative_to(self.root).as_posix(),
                    "badge": p.parent.name,
                    "type": "markdown",
                })

        return tree

    def get_tools_catalog(self) -> List[Dict[str, Any]]:
        """Estrae dinamicamente dal codice Python la scheda tecnica completa di ciascun Tool."""
        tools_list = []
        tools_dir = self.root / "tools"
        if not tools_dir.exists():
            return tools_list

        for t_dir in sorted(tools_dir.iterdir()):
            if not t_dir.is_dir() or t_dir.name.startswith("."):
                continue

            tool_py = t_dir / "tool.py"
            if not tool_py.exists():
                continue

            try:
                source = tool_py.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(source)
                tool_data = {
                    "dir": t_dir.name,
                    "path": tool_py.relative_to(self.root).as_posix(),
                    "class_name": "",
                    "name": t_dir.name,
                    "alias": "",
                    "description": "",
                    "docstring": "",
                    "parameters": {},
                    "parameters_raw": "",
                    "has_readme": (t_dir / "README.md").exists(),
                    "readme_path": (t_dir / "README.md").relative_to(self.root).as_posix() if (t_dir / "README.md").exists() else None,
                }

                for node in tree.body:
                    if isinstance(node, ast.ClassDef):
                        # Trova la classe che eredita da BaseTool o che termina con Tool
                        bases = [ast.unparse(b) for b in node.bases]
                        if "BaseTool" in bases or node.name.endswith("Tool"):
                            tool_data["class_name"] = node.name
                            tool_data["docstring"] = ast.get_docstring(node) or ""

                            for item in node.body:
                                target_name = None
                                target_val_node = None
                                if isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name):
                                    target_name = item.targets[0].id
                                    target_val_node = item.value
                                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                                    target_name = item.target.id
                                    target_val_node = item.value

                                if target_name == "name" and target_val_node:
                                    try:
                                        tool_data["name"] = ast.literal_eval(target_val_node)
                                    except Exception:
                                        tool_data["name"] = ast.unparse(target_val_node).strip("'\"")
                                elif target_name == "alias" and target_val_node:
                                    try:
                                        tool_data["alias"] = ast.literal_eval(target_val_node)
                                    except Exception:
                                        tool_data["alias"] = ast.unparse(target_val_node).strip("'\"")
                                elif target_name == "description" and target_val_node:
                                    try:
                                        tool_data["description"] = ast.literal_eval(target_val_node)
                                    except Exception:
                                        tool_data["description"] = ast.unparse(target_val_node).strip("'\"")
                                elif target_name == "parameters" and target_val_node:
                                    tool_data["parameters_raw"] = ast.unparse(target_val_node)
                                    try:
                                        tool_data["parameters"] = ast.literal_eval(target_val_node)
                                    except Exception:
                                        pass

                if not tool_data["description"] and tool_data["docstring"]:
                    tool_data["description"] = tool_data["docstring"].strip().split("\n")[0]

                tools_list.append(tool_data)
            except Exception as e:
                logger.warning("Errore estrazione tool %s: %s", t_dir.name, e)

        return tools_list

    def get_agents_catalog(self) -> List[Dict[str, Any]]:
        """Estrae dinamicamente lo stato e la configurazione degli Agenti."""
        agents = []
        agents_dir = self.root / "agents"
        if not agents_dir.exists():
            return agents

        for a_dir in sorted(agents_dir.iterdir()):
            if not a_dir.is_dir() or a_dir.name.startswith("."):
                continue

            agent_info = {
                "name": a_dir.name,
                "path": a_dir.relative_to(self.root).as_posix(),
                "identity": "",
                "instructions_summary": "",
                "has_memory": (a_dir / "memory.md").exists(),
                "files": [],
            }

            for doc_name in ["identity.md", "instructions.md", "agent.md", "memory.md"]:
                f = a_dir / doc_name
                if f.exists():
                    try:
                        content = f.read_text(encoding="utf-8", errors="replace")
                        agent_info["files"].append({
                            "name": doc_name,
                            "path": f.relative_to(self.root).as_posix(),
                            "size": len(content),
                            "preview": content[:300],
                        })
                        if doc_name == "identity.md":
                            agent_info["identity"] = content.strip().split("\n")[0].replace("#", "").strip()
                        elif doc_name == "instructions.md" and not agent_info["instructions_summary"]:
                            lines = [l.strip() for l in content.split("\n") if l.strip() and not l.startswith("#")]
                            if lines:
                                agent_info["instructions_summary"] = lines[0]
                    except Exception:
                        pass

            agents.append(agent_info)

        return agents

    def search(self, query: str) -> List[Dict[str, Any]]:
        """Cerca in tempo reale su tutti i documenti, moduli e docstrings."""
        if not query or len(query.strip()) < 2:
            return []

        q = query.lower().strip()
        results = []

        # Scansione di tutti i file rilevanti
        for p in self.root.rglob("*"):
            if any(part in EXCLUDED_DIRS for part in p.parts):
                continue
            if not p.is_file():
                continue
            if p.suffix.lower() not in {".md", ".py", ".yaml", ".yml", ".ini", ".txt"}:
                continue

            try:
                rel_path = p.relative_to(self.root).as_posix()
                content = p.read_text(encoding="utf-8", errors="ignore")
                lines = content.splitlines()

                # Cerca match nelle linee
                matches_in_file = []
                for idx, line in enumerate(lines, 1):
                    if q in line.lower():
                        matches_in_file.append({
                            "line_num": idx,
                            "line_content": line.strip()[:160],
                        })
                        if len(matches_in_file) >= 5:
                            break

                if matches_in_file:
                    category = "Doc"
                    if rel_path.startswith("core/"):
                        category = "Core API"
                    elif rel_path.startswith("tools/"):
                        category = "Tools"
                    elif rel_path.startswith("agents/"):
                        category = "Agenti"
                    elif rel_path.startswith("docs/plans/"):
                        category = "Piani"

                    results.append({
                        "path": rel_path,
                        "name": p.name,
                        "category": category,
                        "match_count": len(matches_in_file),
                        "matches": matches_in_file,
                    })

                if len(results) >= 40:
                    break
            except Exception:
                continue

        return results


class DocsHandler(SimpleHTTPRequestHandler):
    """Handler HTTP asincrono e dinamico per la documentazione interattiva."""

    def __init__(self, *args, scanner: ProjectScanner, **kwargs):
        self.scanner = scanner
        super().__init__(*args, **kwargs)

    def end_headers(self):
        # Disabilita completamente la cache per garantire documentazione SEMPRE aggiornata
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def _send_json(self, data: Any, status: int = HTTPStatus.OK):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_html(self, html_content: str, status: int = HTTPStatus.OK):
        payload = html_content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _safe_resolve(self, rel_path: str) -> Optional[Path]:
        """Risolve un percorso relativo verificando che resti all'interno del progetto."""
        try:
            target = (self.scanner.root / rel_path).resolve()
            if self.scanner.root.resolve() in target.parents or target == self.scanner.root.resolve():
                return target
        except Exception:
            pass
        return None

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # Routing API
        if path == "/api/status":
            self._send_json(self.scanner.get_stats())
            return

        if path == "/api/tree":
            self._send_json(self.scanner.get_tree())
            return

        if path == "/api/tools":
            self._send_json(self.scanner.get_tools_catalog())
            return

        if path == "/api/agents":
            self._send_json(self.scanner.get_agents_catalog())
            return

        if path == "/api/search":
            q = query.get("q", [""])[0]
            self._send_json(self.scanner.search(q))
            return

        if path == "/api/doc":
            rel_path = query.get("path", [""])[0]
            target = self._safe_resolve(rel_path)
            if not target or not target.is_file():
                self._send_json({"error": "File non trovato o percorso non valido"}, status=HTTPStatus.NOT_FOUND)
                return

            try:
                content = target.read_text(encoding="utf-8", errors="replace")
                stat = target.stat()
                file_type = "markdown"
                if target.suffix == ".py":
                    file_type = "python"
                elif target.suffix in {".yaml", ".yml"}:
                    file_type = "yaml"
                elif target.suffix == ".json":
                    file_type = "json"
                elif target.suffix == ".ini":
                    file_type = "ini"

                self._send_json({
                    "path": rel_path,
                    "name": target.name,
                    "type": file_type,
                    "size": stat.st_size,
                    "modified": datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "content": content,
                })
            except Exception as e:
                self._send_json({"error": str(e)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/api/inspect":
            rel_path = query.get("path", [""])[0]
            target = self._safe_resolve(rel_path)
            if not target or not target.is_file() or target.suffix != ".py":
                self._send_json({"error": "File Python non valido"}, status=HTTPStatus.NOT_FOUND)
                return

            analysis = ASTDocumentationInspector.inspect_file(target)
            analysis["path"] = rel_path
            analysis["name"] = target.name
            stat = target.stat()
            analysis["modified"] = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            self._send_json(analysis)
            return

        # Pagina Web principale
        if path == "/" or path == "/index.html":
            self._send_html(render_html_portal())
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Risorsa non trovata")


def render_html_portal() -> str:
    """Genera al volo la Single Page Application interattiva per la documentazione."""
    return """<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>CecioClaw — Documentazione Interattiva</title>
  
  <!-- CDNs con fallback offline trasparente -->
  <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/github-dark.min.css" id="hljs-theme">
  <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/highlight.min.js"></script>
  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
  
  <style>
    :root {
      --bg-base: #0f172a;
      --bg-surface: #1e293b;
      --bg-card: #243247;
      --border-color: #334155;
      --text-main: #f8fafc;
      --text-muted: #94a3b8;
      --primary: #38bdf8;
      --primary-hover: #0284c7;
      --accent: #a855f7;
      --badge-bg: rgba(56, 189, 248, 0.15);
      --badge-text: #38bdf8;
      --code-bg: #090d16;
      --sidebar-width: 320px;
      --header-height: 60px;
    }

    [data-theme="light"] {
      --bg-base: #f8fafc;
      --bg-surface: #ffffff;
      --bg-card: #f1f5f9;
      --border-color: #cbd5e1;
      --text-main: #0f172a;
      --text-muted: #64748b;
      --primary: #0284c7;
      --primary-hover: #0369a1;
      --accent: #9333ea;
      --badge-bg: rgba(2, 132, 199, 0.12);
      --badge-text: #0284c7;
      --code-bg: #1e293b;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
      background: var(--bg-base);
      color: var(--text-main);
      height: 100vh;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    /* HEADER */
    header {
      height: var(--header-height);
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border-color);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 1.5rem;
      z-index: 20;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 0.75rem;
      font-weight: 700;
      font-size: 1.15rem;
      letter-spacing: -0.025em;
    }
    .brand-logo {
      width: 28px;
      height: 28px;
      background: linear-gradient(135deg, var(--primary), var(--accent));
      border-radius: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 0.95rem;
      color: #fff;
    }
    .live-badge {
      font-size: 0.65rem;
      font-weight: 700;
      text-transform: uppercase;
      background: #10b98122;
      color: #10b981;
      border: 1px solid #10b98155;
      padding: 0.15rem 0.45rem;
      border-radius: 9999px;
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
    }
    .live-badge::before {
      content: "";
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: #10b981;
      display: inline-block;
      animation: pulse 2s infinite;
    }
    @keyframes pulse {
      0%, 100% { opacity: 1; }
      50% { opacity: 0.4; }
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 0.75rem;
    }
    .stats-bar {
      display: flex;
      gap: 1rem;
      font-size: 0.8rem;
      color: var(--text-muted);
      border-right: 1px solid var(--border-color);
      padding-right: 1rem;
    }
    .stat-item strong { color: var(--text-main); }

    .search-box {
      position: relative;
      width: 280px;
    }
    .search-box input {
      width: 100%;
      background: var(--bg-base);
      border: 1px solid var(--border-color);
      border-radius: 6px;
      padding: 0.4rem 0.6rem 0.4rem 2rem;
      color: var(--text-main);
      font-size: 0.85rem;
      outline: none;
      transition: border-color 0.2s;
    }
    .search-box input:focus { border-color: var(--primary); }
    .search-icon {
      position: absolute;
      left: 0.6rem;
      top: 50%;
      transform: translateY(-50%);
      font-size: 0.8rem;
      color: var(--text-muted);
      pointer-events: none;
    }
    .btn {
      background: var(--bg-card);
      border: 1px solid var(--border-color);
      color: var(--text-main);
      border-radius: 6px;
      padding: 0.4rem 0.75rem;
      font-size: 0.85rem;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      transition: background 0.15s, border-color 0.15s;
    }
    .btn:hover {
      background: var(--border-color);
    }
    .btn-primary {
      background: var(--primary);
      color: #fff;
      border: none;
    }
    .btn-primary:hover {
      background: var(--primary-hover);
    }

    /* MAIN CONTAINER */
    .app-container {
      display: flex;
      flex: 1;
      height: calc(100vh - var(--header-height));
      overflow: hidden;
    }

    /* SIDEBAR */
    aside {
      width: var(--sidebar-width);
      min-width: 280px;
      background: var(--bg-surface);
      border-right: 1px solid var(--border-color);
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .sidebar-header {
      padding: 0.75rem 1rem;
      border-bottom: 1px solid var(--border-color);
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .sidebar-filter {
      width: 100%;
      background: var(--bg-base);
      border: 1px solid var(--border-color);
      border-radius: 6px;
      padding: 0.35rem 0.5rem;
      color: var(--text-main);
      font-size: 0.8rem;
    }
    .nav-scroll {
      flex: 1;
      overflow-y: auto;
      padding: 0.75rem 0.5rem;
    }
    .nav-section {
      margin-bottom: 1.25rem;
    }
    .nav-section-title {
      font-size: 0.7rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-muted);
      padding: 0.25rem 0.6rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .nav-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0.4rem 0.6rem;
      border-radius: 6px;
      font-size: 0.825rem;
      color: var(--text-muted);
      cursor: pointer;
      text-decoration: none;
      transition: background 0.15s, color 0.15s;
      margin-bottom: 2px;
      user-select: none;
    }
    .nav-item:hover {
      background: var(--bg-card);
      color: var(--text-main);
    }
    .nav-item.active {
      background: var(--badge-bg);
      color: var(--primary);
      font-weight: 600;
    }
    .nav-badge {
      font-size: 0.65rem;
      padding: 0.1rem 0.4rem;
      border-radius: 4px;
      background: var(--border-color);
      color: var(--text-muted);
    }
    .nav-item.active .nav-badge {
      background: var(--primary);
      color: #fff;
    }
    .nav-group-title {
      font-size: 0.75rem;
      font-weight: 600;
      color: var(--text-main);
      padding: 0.3rem 0.6rem;
      margin-top: 0.4rem;
      display: flex;
      align-items: center;
      gap: 0.35rem;
    }

    /* VIEWPORT */
    main {
      flex: 1;
      display: flex;
      flex-direction: column;
      background: var(--bg-base);
      overflow: hidden;
    }
    .doc-header {
      padding: 0.75rem 1.5rem;
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border-color);
      display: flex;
      align-items: center;
      justify-content: space-between;
      min-height: 52px;
    }
    .doc-path {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      font-size: 0.85rem;
      font-family: monospace;
      color: var(--text-muted);
    }
    .doc-path strong {
      color: var(--text-main);
    }
    .doc-meta {
      display: flex;
      align-items: center;
      gap: 1rem;
      font-size: 0.8rem;
      color: var(--text-muted);
    }
    .view-toggle {
      display: flex;
      background: var(--bg-base);
      border: 1px solid var(--border-color);
      border-radius: 6px;
      overflow: hidden;
    }
    .view-btn {
      padding: 0.25rem 0.65rem;
      font-size: 0.75rem;
      background: transparent;
      border: none;
      color: var(--text-muted);
      cursor: pointer;
    }
    .view-btn.active {
      background: var(--primary);
      color: #fff;
      font-weight: 600;
    }

    .doc-content {
      flex: 1;
      overflow-y: auto;
      padding: 2rem;
    }

    /* MARKDOWN STYLING */
    .markdown-body {
      max-width: 900px;
      margin: 0 auto;
      line-height: 1.65;
      font-size: 0.95rem;
    }
    .markdown-body h1 {
      font-size: 1.85rem;
      border-bottom: 1px solid var(--border-color);
      padding-bottom: 0.5rem;
      margin-bottom: 1.25rem;
      color: var(--text-main);
    }
    .markdown-body h2 {
      font-size: 1.4rem;
      margin-top: 1.8rem;
      margin-bottom: 0.75rem;
      border-bottom: 1px solid var(--border-color);
      padding-bottom: 0.3rem;
      color: var(--text-main);
    }
    .markdown-body h3 {
      font-size: 1.15rem;
      margin-top: 1.4rem;
      margin-bottom: 0.5rem;
      color: var(--text-main);
    }
    .markdown-body p, .markdown-body ul, .markdown-body ol {
      margin-bottom: 1rem;
    }
    .markdown-body ul, .markdown-body ol {
      padding-left: 1.5rem;
    }
    .markdown-body li {
      margin-bottom: 0.35rem;
    }
    .markdown-body blockquote {
      border-left: 4px solid var(--primary);
      background: var(--bg-card);
      padding: 0.75rem 1rem;
      border-radius: 0 6px 6px 0;
      margin-bottom: 1rem;
      color: var(--text-main);
    }
    .markdown-body table {
      width: 100%;
      border-collapse: collapse;
      margin-bottom: 1.5rem;
      border-radius: 6px;
      overflow: hidden;
    }
    .markdown-body th, .markdown-body td {
      border: 1px solid var(--border-color);
      padding: 0.6rem 0.85rem;
      text-align: left;
    }
    .markdown-body th {
      background: var(--bg-card);
      font-weight: 600;
    }
    .markdown-body code {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.85em;
      background: var(--bg-card);
      padding: 0.15rem 0.35rem;
      border-radius: 4px;
      color: var(--primary);
    }
    .markdown-body pre {
      background: var(--code-bg);
      border: 1px solid var(--border-color);
      border-radius: 8px;
      padding: 1rem;
      overflow-x: auto;
      margin-bottom: 1.25rem;
    }
    .markdown-body pre code {
      background: transparent;
      padding: 0;
      color: inherit;
      font-size: 0.85rem;
    }

    /* AST PYTHON API VIEW */
    .api-container {
      max-width: 950px;
      margin: 0 auto;
    }
    .api-header {
      background: var(--bg-surface);
      border: 1px solid var(--border-color);
      border-radius: 8px;
      padding: 1.25rem;
      margin-bottom: 1.5rem;
    }
    .api-header h2 {
      font-size: 1.35rem;
      display: flex;
      align-items: center;
      gap: 0.5rem;
      margin-bottom: 0.5rem;
    }
    .api-docstring {
      background: var(--bg-card);
      border-left: 4px solid var(--accent);
      padding: 0.75rem 1rem;
      border-radius: 0 6px 6px 0;
      font-size: 0.9rem;
      color: var(--text-main);
      white-space: pre-wrap;
      font-family: inherit;
      line-height: 1.5;
    }
    .class-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-color);
      border-radius: 8px;
      margin-bottom: 1.5rem;
      overflow: hidden;
    }
    .class-header {
      background: var(--bg-card);
      padding: 0.85rem 1.25rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 1px solid var(--border-color);
    }
    .class-name {
      font-size: 1.15rem;
      font-weight: 700;
      color: var(--primary);
      font-family: monospace;
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }
    .method-item {
      padding: 1rem 1.25rem;
      border-bottom: 1px solid var(--border-color);
    }
    .method-item:last-child { border-bottom: none; }
    .method-sig {
      font-family: monospace;
      font-size: 0.9rem;
      color: var(--text-main);
      margin-bottom: 0.4rem;
    }
    .method-sig .fn-name { color: #f59e0b; font-weight: 600; }
    .method-sig .fn-async { color: var(--accent); font-weight: 600; margin-right: 0.3rem; }
    .method-sig .fn-arg { color: #94a3b8; }
    .method-sig .fn-type { color: #38bdf8; }
    .method-sig .fn-ret { color: #10b981; }
    .method-doc {
      font-size: 0.85rem;
      color: var(--text-muted);
      white-space: pre-wrap;
      margin-left: 1rem;
      border-left: 2px solid var(--border-color);
      padding-left: 0.75rem;
      margin-top: 0.3rem;
    }

    /* RAW CODE VIEW */
    .raw-code-container {
      max-width: 1000px;
      margin: 0 auto;
    }
    .raw-code-container pre {
      background: var(--code-bg);
      border: 1px solid var(--border-color);
      border-radius: 8px;
      padding: 1rem;
      overflow-x: auto;
      font-size: 0.85rem;
      line-height: 1.5;
    }

    /* TOOLS & AGENTS SPECIAL VIEWS */
    .tool-hero {
      background: var(--bg-surface);
      border: 1px solid var(--border-color);
      border-radius: 8px;
      padding: 1.5rem;
      margin-bottom: 1.5rem;
    }
    .tool-title {
      font-size: 1.6rem;
      font-weight: 700;
      color: var(--primary);
      display: flex;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.5rem;
    }
    .schema-table {
      width: 100%;
      border-collapse: collapse;
      margin-top: 1rem;
    }
    .schema-table th, .schema-table td {
      border: 1px solid var(--border-color);
      padding: 0.6rem 0.85rem;
      text-align: left;
      font-size: 0.85rem;
    }
    .schema-table th { background: var(--bg-card); font-weight: 600; }

    /* SEARCH OVERLAY */
    .search-overlay {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.6);
      backdrop-filter: blur(4px);
      z-index: 100;
      display: none;
      align-items: flex-start;
      justify-content: center;
      padding-top: 10vh;
    }
    .search-overlay.active { display: flex; }
    .search-modal {
      width: 650px;
      background: var(--bg-surface);
      border: 1px solid var(--border-color);
      border-radius: 10px;
      box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.5);
      overflow: hidden;
      display: flex;
      flex-direction: column;
      max-height: 75vh;
    }
    .search-modal-header {
      padding: 0.75rem 1rem;
      border-bottom: 1px solid var(--border-color);
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }
    .search-modal-input {
      flex: 1;
      background: transparent;
      border: none;
      color: var(--text-main);
      font-size: 1.05rem;
      outline: none;
    }
    .search-results {
      overflow-y: auto;
      padding: 0.5rem;
    }
    .search-result-item {
      padding: 0.65rem 0.85rem;
      border-radius: 6px;
      cursor: pointer;
      margin-bottom: 0.25rem;
      transition: background 0.15s;
    }
    .search-result-item:hover { background: var(--bg-card); }
    .search-result-title {
      font-weight: 600;
      font-size: 0.9rem;
      color: var(--primary);
      display: flex;
      justify-content: space-between;
    }
    .search-result-snippet {
      font-size: 0.8rem;
      color: var(--text-muted);
      margin-top: 0.25rem;
      font-family: monospace;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
  </style>
</head>
<body>

  <!-- HEADER -->
  <header>
    <div class="brand">
      <div class="brand-logo">C</div>
      <span>CecioClaw Docs</span>
      <div class="live-badge" title="Rilevamento dinamico a tempo di esecuzione">Live Runtime</div>
    </div>

    <div class="header-actions">
      <div class="stats-bar" id="stats-bar">
        <span class="stat-item"><strong id="stat-docs">-</strong> Documenti</span>
        <span class="stat-item"><strong id="stat-tools">-</strong> Tools</span>
        <span class="stat-item"><strong id="stat-agents">-</strong> Agenti</span>
        <span class="stat-item"><strong id="stat-core">-</strong> Moduli Core</span>
      </div>

      <div class="search-box" onclick="openSearchModal()">
        <span class="search-icon">🔍</span>
        <input type="text" placeholder="Cerca docs, API, tools... (Ctrl+K)" readonly>
      </div>

      <button class="btn" onclick="refreshProject(true)" title="Ricarica l'albero e aggiorna le modifiche">
        🔄 Ricarica
      </button>

      <button class="btn" id="theme-btn" onclick="toggleTheme()" title="Cambia tema">
        🌓
      </button>
    </div>
  </header>

  <!-- APP CONTAINER -->
  <div class="app-container">
    <!-- SIDEBAR -->
    <aside>
      <div class="sidebar-header">
        <input type="text" class="sidebar-filter" id="sidebar-filter" placeholder="Filtra menu..." oninput="filterSidebar()">
      </div>
      <div class="nav-scroll" id="nav-tree">
        <!-- Generato dinamicamente via JS -->
      </div>
    </aside>

    <!-- MAIN VIEW -->
    <main>
      <div class="doc-header">
        <div class="doc-path" id="doc-breadcrumb">
          <span>Seleziona un elemento dal menu laterale</span>
        </div>
        <div class="doc-meta">
          <div class="view-toggle" id="view-toggle" style="display: none;">
            <button class="view-btn active" id="btn-view-api" onclick="switchView('api')">Vista API</button>
            <button class="view-btn" id="btn-view-code" onclick="switchView('code')">Sorgente</button>
          </div>
          <span id="doc-modified"></span>
          <button class="btn" id="btn-copy" onclick="copyCurrentContent()" title="Copia contenuto">📋 Copia</button>
        </div>
      </div>

      <div class="doc-content" id="doc-content">
        <div class="markdown-body" id="doc-body">
          <!-- Contenuto caricato al volo -->
        </div>
      </div>
    </main>
  </div>

  <!-- SEARCH OVERLAY MODAL -->
  <div class="search-overlay" id="search-overlay" onclick="closeSearchModal(event)">
    <div class="search-modal" onclick="event.stopPropagation()">
      <div class="search-modal-header">
        <span>🔍</span>
        <input type="text" class="search-modal-input" id="search-input" placeholder="Cerca codice, funzioni, tools, markdown..." oninput="handleSearch(this.value)">
        <button class="btn" style="padding: 0.2rem 0.5rem;" onclick="closeSearchModal()">Esc</button>
      </div>
      <div class="search-results" id="search-results">
        <div style="padding: 1.5rem; text-align: center; color: var(--text-muted); font-size: 0.9rem;">
          Digita almeno 2 caratteri per cercare in tutto il progetto in tempo reale...
        </div>
      </div>
    </div>
  </div>

  <script>
    // STATO APPLICAZIONE (100% DINAMICO IN MEMORIA)
    let currentPath = "README.md";
    let currentType = "markdown";
    let currentViewMode = "api"; // 'api' oppure 'code'
    let currentRawContent = "";
    let currentInspectData = null;
    let projectTree = null;

    // Inizializzazione Mermaid se presente
    if (window.mermaid) {
      mermaid.initialize({ startOnLoad: false, theme: 'dark' });
    }

    // CARICAMENTO INIZIALE
    window.addEventListener("DOMContentLoaded", async () => {
      initTheme();
      await refreshProject(false);
      // Carica README.md per default
      loadDocument("README.md", "markdown");
    });

    // HOTKEYS
    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openSearchModal();
      } else if (e.key === "Escape") {
        closeSearchModal();
      }
    });

    // TEMA DARK / LIGHT
    function initTheme() {
      const saved = localStorage.getItem("cecioclaw-theme") || "dark";
      document.documentElement.setAttribute("data-theme", saved);
      updateHljsTheme(saved);
    }

    function toggleTheme() {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("cecioclaw-theme", next);
      updateHljsTheme(next);
      if (window.mermaid) {
        mermaid.initialize({ startOnLoad: false, theme: next === "dark" ? "dark" : "default" });
      }
    }

    function updateHljsTheme(theme) {
      const link = document.getElementById("hljs-theme");
      if (link) {
        link.href = theme === "dark" 
          ? "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/github-dark.min.css"
          : "https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/github.min.css";
      }
    }

    // AGGIORNAMENTO DINAMICO
    async function refreshProject(showNotification = true) {
      try {
        const [statsRes, treeRes] = await Promise.all([
          fetch("/api/status", { cache: "no-store" }),
          fetch("/api/tree", { cache: "no-store" })
        ]);
        const stats = await statsRes.json();
        projectTree = await treeRes.json();

        // Aggiorna Stats Header
        document.getElementById("stat-docs").innerText = stats.docs_count;
        document.getElementById("stat-tools").innerText = stats.tools_count;
        document.getElementById("stat-agents").innerText = stats.agents_count;
        document.getElementById("stat-core").innerText = stats.core_modules_count;

        // Renderizza Sidebar
        renderSidebar(projectTree);

        if (showNotification) {
          // Ricarica anche il documento corrente per mostrare subito le modifiche salvate
          if (currentPath) {
            loadDocument(currentPath, currentType);
          }
        }
      } catch (err) {
        console.error("Errore aggiornamento:", err);
      }
    }

    // RENDERIZZA SIDEBAR
    function renderSidebar(tree) {
      const container = document.getElementById("nav-tree");
      let html = "";

      // 1. Guide & Readme
      if (tree.guides && tree.guides.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">📘 Guide & Panoramica</div>`;
        tree.guides.forEach(item => {
          html += `<div class="nav-item ${item.path === currentPath ? 'active' : ''}" onclick="loadDocument('${item.path}', '${item.type}')">
            <span>${item.title}</span>
            <span class="nav-badge">${item.badge}</span>
          </div>`;
        });
        html += `</div>`;
      }

      // 2. Piani e Milestone
      if (tree.plans && tree.plans.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">🗺️ Piani & Milestone</div>`;
        tree.plans.forEach(plan => {
          if (plan.group) {
            html += `<div class="nav-group-title">📁 ${plan.group}</div>`;
            plan.items.forEach(item => {
              html += `<div class="nav-item ${item.path === currentPath ? 'active' : ''}" onclick="loadDocument('${item.path}', '${item.type}')">
                <span style="font-size:0.8rem;">${item.title}</span>
                <span class="nav-badge">${item.badge}</span>
              </div>`;
            });
          } else {
            html += `<div class="nav-item ${plan.path === currentPath ? 'active' : ''}" onclick="loadDocument('${plan.path}', '${plan.type}')">
              <span>${plan.title}</span>
              <span class="nav-badge">${plan.badge}</span>
            </div>`;
          }
        });
        html += `</div>`;
      }

      // 3. Agenti
      if (tree.agents && tree.agents.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">🤖 Agenti CecioClaw</div>`;
        tree.agents.forEach(agent => {
          html += `<div class="nav-group-title">🤖 ${agent.name}</div>`;
          agent.docs.forEach(doc => {
            html += `<div class="nav-item ${doc.path === currentPath ? 'active' : ''}" onclick="loadDocument('${doc.path}', '${doc.type}')">
              <span>${doc.title}</span>
            </div>`;
          });
        });
        html += `</div>`;
      }

      // 4. Tools Dispatcher
      if (tree.tools && tree.tools.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">🛠️ Tools Dispatcher (${tree.tools.length})</div>`;
        tree.tools.forEach(tool => {
          const targetPath = tool.has_py ? tool.py_path : tool.readme_path;
          const targetType = tool.has_py ? "tool_inspector" : "markdown";
          html += `<div class="nav-item ${targetPath === currentPath ? 'active' : ''}" onclick="loadToolView('${tool.name}', '${tool.py_path}')">
            <span>⚙️ ${tool.name}</span>
            <span class="nav-badge">Tool</span>
          </div>`;
        });
        html += `</div>`;
      }

      // 5. Core Modules (API)
      if (tree.core && tree.core.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">🧩 Moduli Core (API Python)</div>`;
        tree.core.forEach(pkg => {
          html += `<div class="nav-group-title">📦 ${pkg.package}</div>`;
          pkg.modules.forEach(mod => {
            html += `<div class="nav-item ${mod.path === currentPath ? 'active' : ''}" onclick="loadPythonAPI('${mod.path}')">
              <span style="font-family: monospace; font-size: 0.8rem;">${mod.title}</span>
              <span class="nav-badge">${mod.is_init ? 'pkg' : 'py'}</span>
            </div>`;
          });
        });
        html += `</div>`;
      }

      // 6. Configurazioni & Template
      if (tree.configs && tree.configs.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">⚙️ Configurazioni</div>`;
        tree.configs.forEach(cfg => {
          html += `<div class="nav-item ${cfg.path === currentPath ? 'active' : ''}" onclick="loadDocument('${cfg.path}', '${cfg.type}')">
            <span>${cfg.title}</span>
            <span class="nav-badge">${cfg.badge}</span>
          </div>`;
        });
        html += `</div>`;
      }

      // 7. Workspace Context
      if (tree.workspace && tree.workspace.length > 0) {
        html += `<div class="nav-section">
          <div class="nav-section-title">🗂️ Workspace Context</div>`;
        tree.workspace.forEach(ws => {
          html += `<div class="nav-item ${ws.path === currentPath ? 'active' : ''}" onclick="loadDocument('${ws.path}', '${ws.type}')">
            <span>${ws.title}</span>
            <span class="nav-badge">${ws.badge}</span>
          </div>`;
        });
        html += `</div>`;
      }

      container.innerHTML = html;
    }

    // FILTRO SIDEBAR
    function filterSidebar() {
      const q = document.getElementById("sidebar-filter").value.toLowerCase();
      const items = document.querySelectorAll("#nav-tree .nav-item, #nav-tree .nav-group-title");
      items.forEach(el => {
        if (!q || el.innerText.toLowerCase().includes(q)) {
          el.style.display = "";
        } else {
          el.style.display = "none";
        }
      });
    }

    // CARICAMENTO DOCUMENTO GENERICO (MARKDOWN, YAML, TESTO)
    async function loadDocument(relPath, type) {
      currentPath = relPath;
      currentType = type;
      document.getElementById("view-toggle").style.display = "none";
      updateActiveNavItem(relPath);

      document.getElementById("doc-breadcrumb").innerHTML = `<span>Documento:</span> <strong>${relPath}</strong>`;
      document.getElementById("doc-body").innerHTML = `<div style="text-align:center; padding: 2rem; color: var(--text-muted);">Caricamento dinamico dal filesystem...</div>`;

      try {
        const res = await fetch(`/api/doc?path=${encodeURIComponent(relPath)}`, { cache: "no-store" });
        if (!res.ok) throw new Error("File non trovato");
        const data = await res.json();

        currentRawContent = data.content;
        document.getElementById("doc-modified").innerText = `Modificato: ${data.modified} (${formatBytes(data.size)})`;

        if (data.type === "markdown") {
          renderMarkdown(data.content);
        } else {
          renderCodeBlock(data.content, data.type);
        }
      } catch (err) {
        document.getElementById("doc-body").innerHTML = `<div style="color: #ef4444; padding: 2rem;">Errore nel caricamento del file: ${err.message}</div>`;
      }
    }

    // CARICAMENTO TOOL VIEW DEDICATA
    async function loadToolView(toolName, pyPath) {
      currentPath = pyPath;
      currentType = "tool";
      document.getElementById("view-toggle").style.display = "flex";
      document.getElementById("btn-view-api").classList.add("active");
      document.getElementById("btn-view-code").classList.remove("active");
      currentViewMode = "api";
      updateActiveNavItem(pyPath);

      document.getElementById("doc-breadcrumb").innerHTML = `<span>Tool:</span> <strong>${toolName}</strong> (${pyPath})`;
      document.getElementById("doc-body").innerHTML = `<div style="text-align:center; padding: 2rem; color: var(--text-muted);">Ispezione dinamica AST del Tool...</div>`;

      try {
        const [toolsRes, rawRes] = await Promise.all([
          fetch(`/api/tools`, { cache: "no-store" }),
          fetch(`/api/doc?path=${encodeURIComponent(pyPath)}`, { cache: "no-store" })
        ]);
        const toolsList = await toolsRes.json();
        const rawData = await rawRes.json();

        currentRawContent = rawData.content;
        document.getElementById("doc-modified").innerText = `Modificato: ${rawData.modified}`;

        const tool = toolsList.find(t => t.name === toolName || t.dir === toolName) || {
          name: toolName,
          class_name: "Tool",
          description: "Nessuna descrizione",
          parameters: {}
        };

        renderToolDetails(tool);
      } catch (err) {
        document.getElementById("doc-body").innerHTML = `<div style="color: #ef4444; padding: 2rem;">Errore tool: ${err.message}</div>`;
      }
    }

    // RENDERIZZA DETTAGLI TOOL
    function renderToolDetails(tool) {
      let paramsHtml = "";
      const props = tool.parameters?.properties || {};
      const required = tool.parameters?.required || [];

      if (Object.keys(props).length > 0) {
        paramsHtml += `<table class="schema-table">
          <thead>
            <tr>
              <th>Parametro</th>
              <th>Tipo</th>
              <th>Obbligatorio</th>
              <th>Default</th>
              <th>Descrizione</th>
            </tr>
          </thead>
          <tbody>`;
        for (const [propName, propDef] of Object.entries(props)) {
          const isReq = required.includes(propName);
          paramsHtml += `<tr>
            <td><code style="color: var(--primary); font-weight: 600;">${propName}</code></td>
            <td><code>${propDef.type || 'any'}</code></td>
            <td><span class="nav-badge" style="background:${isReq ? '#ef444433' : 'var(--border-color)'}; color:${isReq ? '#ef4444' : 'inherit'}; font-weight:${isReq ? 'bold' : 'normal'};">${isReq ? 'SI' : 'No'}</span></td>
            <td><code>${propDef.default !== undefined ? JSON.stringify(propDef.default) : '-'}</code></td>
            <td>${escapeHtml(propDef.description || '')}</td>
          </tr>`;
        }
        paramsHtml += `</tbody></table>`;
      } else {
        paramsHtml = `<div style="color: var(--text-muted); font-size: 0.85rem; padding: 0.5rem 0;">Nessun parametro richiesto oppure schema libero.</div>`;
      }

      let html = `
        <div class="tool-hero">
          <div class="tool-title">
            <span>🛠️ ${tool.name}</span>
            ${tool.alias ? `<span class="nav-badge" style="font-size:0.8rem;">Alias: ${tool.alias}</span>` : ''}
            <span class="nav-badge" style="background: var(--badge-bg); color: var(--primary); font-size:0.8rem;">${tool.class_name}</span>
          </div>
          <p style="font-size: 1.05rem; color: var(--text-main); margin-top: 0.5rem; line-height: 1.5;">
            ${escapeHtml(tool.description)}
          </p>
        </div>

        <h3 style="margin-bottom: 0.75rem;">📋 Parametri & Schema JSON</h3>
        ${paramsHtml}

        <h3 style="margin-top: 2rem; margin-bottom: 0.75rem;">📖 Documentazione Estesa / Docstring</h3>
        <div class="api-docstring">${escapeHtml(tool.docstring || 'Nessun docstring presente')}</div>
      `;

      if (tool.parameters_raw) {
        html += `
          <h3 style="margin-top: 2rem; margin-bottom: 0.75rem;">⚙️ Definizione Schema Parametri (Python AST)</h3>
          <pre><code class="language-python">${escapeHtml(tool.parameters_raw)}</code></pre>
        `;
      }

      document.getElementById("doc-body").innerHTML = html;
      applyHighlighting();
    }

    // CARICAMENTO ISPEZIONE PYTHON API
    async function loadPythonAPI(relPath) {
      currentPath = relPath;
      currentType = "python";
      document.getElementById("view-toggle").style.display = "flex";
      document.getElementById("btn-view-api").classList.add("active");
      document.getElementById("btn-view-code").classList.remove("active");
      currentViewMode = "api";
      updateActiveNavItem(relPath);

      document.getElementById("doc-breadcrumb").innerHTML = `<span>Modulo Python:</span> <strong>${relPath}</strong>`;
      document.getElementById("doc-body").innerHTML = `<div style="text-align:center; padding: 2rem; color: var(--text-muted);">Analisi AST del modulo in corso...</div>`;

      try {
        const [inspectRes, rawRes] = await Promise.all([
          fetch(`/api/inspect?path=${encodeURIComponent(relPath)}`, { cache: "no-store" }),
          fetch(`/api/doc?path=${encodeURIComponent(relPath)}`, { cache: "no-store" })
        ]);

        currentInspectData = await inspectRes.json();
        const rawData = await rawRes.json();
        currentRawContent = rawData.content;
        document.getElementById("doc-modified").innerText = `Modificato: ${currentInspectData.modified} (${currentInspectData.line_count} righe)`;

        renderPythonAPIView(currentInspectData);
      } catch (err) {
        document.getElementById("doc-body").innerHTML = `<div style="color: #ef4444; padding: 2rem;">Errore ispezione modulo: ${err.message}</div>`;
      }
    }

    // RENDERIZZA VISTA API PYTHON
    function renderPythonAPIView(data) {
      let html = `<div class="api-container">`;

      // Header del modulo
      html += `
        <div class="api-header">
          <h2>📦 Modulo <code style="color:var(--primary);">${data.name}</code></h2>
          <div style="font-size: 0.8rem; color: var(--text-muted); margin-bottom: 0.75rem;">${data.path}</div>
          ${data.module_doc ? `<div class="api-docstring">${escapeHtml(data.module_doc)}</div>` : '<div style="color: var(--text-muted); font-size: 0.85rem; font-style: italic;">Nessuna documentazione a livello di modulo</div>'}
        </div>
      `;

      // Classi
      if (data.classes && data.classes.length > 0) {
        html += `<h3 style="margin-bottom: 1rem;">Classi (${data.classes.length})</h3>`;
        data.classes.forEach(cls => {
          html += `
            <div class="class-card">
              <div class="class-header">
                <div class="class-name">
                  <span class="nav-badge" style="background: #3b82f633; color: #60a5fa;">class</span>
                  <span>${cls.name}</span>
                  ${cls.bases.length ? `<span style="font-size:0.8rem; color:var(--text-muted); font-weight:normal;">(${cls.bases.join(', ')})</span>` : ''}
                </div>
                <span class="nav-badge">Linee ${cls.line_start}-${cls.line_end}</span>
              </div>
              ${cls.docstring ? `<div style="padding: 0.85rem 1.25rem;"><div class="api-docstring">${escapeHtml(cls.docstring)}</div></div>` : ''}
              
              <div class="methods-list">
                ${cls.methods.map(m => `
                  <div class="method-item">
                    <div class="method-sig">
                      ${m.is_async ? `<span class="fn-async">async def</span>` : `<span style="color:var(--text-muted);">def</span>`}
                      <span class="fn-name">${m.name}</span>(${m.args.map(a => `<span class="fn-arg">${a.name}</span>${a.type ? `: <span class="fn-type">${escapeHtml(a.type)}</span>` : ''}${a.default ? ` = ${escapeHtml(a.default)}` : ''}`).join(', ')})${m.return_type ? ` -> <span class="fn-ret">${escapeHtml(m.return_type)}</span>` : ''}
                    </div>
                    ${m.docstring ? `<div class="method-doc">${escapeHtml(m.docstring)}</div>` : ''}
                  </div>
                `).join('')}
              </div>
            </div>
          `;
        });
      }

      // Funzioni Top-Level
      if (data.functions && data.functions.length > 0) {
        html += `<h3 style="margin-top: 2rem; margin-bottom: 1rem;">Funzioni Top-Level (${data.functions.length})</h3>
        <div class="class-card">`;
        data.functions.forEach(fn => {
          html += `
            <div class="method-item">
              <div class="method-sig">
                ${fn.is_async ? `<span class="fn-async">async def</span>` : `<span style="color:var(--text-muted);">def</span>`}
                <span class="fn-name">${fn.name}</span>(${fn.args.map(a => `<span class="fn-arg">${a.name}</span>${a.type ? `: <span class="fn-type">${escapeHtml(a.type)}</span>` : ''}${a.default ? ` = ${escapeHtml(a.default)}` : ''}`).join(', ')})${fn.return_type ? ` -> <span class="fn-ret">${escapeHtml(fn.return_type)}</span>` : ''}
              </div>
              ${fn.docstring ? `<div class="method-doc">${escapeHtml(fn.docstring)}</div>` : ''}
            </div>
          `;
        });
        html += `</div>`;
      }

      html += `</div>`;
      document.getElementById("doc-body").innerHTML = html;
    }

    // SWITCH VISTA CODICE / API
    function switchView(mode) {
      currentViewMode = mode;
      document.getElementById("btn-view-api").classList.toggle("active", mode === "api");
      document.getElementById("btn-view-code").classList.toggle("active", mode === "code");

      if (mode === "code") {
        renderCodeBlock(currentRawContent, "python");
      } else {
        if (currentType === "tool") {
          loadToolView(currentPath.split('/')[1] || currentPath, currentPath);
        } else if (currentInspectData) {
          renderPythonAPIView(currentInspectData);
        }
      }
    }

    // RENDERIZZA MARKDOWN (CON DIAGRAMMI MERMAID & HIGHLIGHT)
    function renderMarkdown(mdContent) {
      const container = document.getElementById("doc-body");
      if (window.marked) {
        container.innerHTML = marked.parse(mdContent);
        applyHighlighting();
        renderMermaidDiagrams();
      } else {
        // Fallback offline leggero
        container.innerHTML = `<pre style="white-space: pre-wrap; font-family: inherit;">${escapeHtml(mdContent)}</pre>`;
      }
    }

    // RENDERIZZA BLOCCO CODICE
    function renderCodeBlock(content, lang) {
      const container = document.getElementById("doc-body");
      container.innerHTML = `
        <div class="raw-code-container">
          <pre><code class="language-${lang}">${escapeHtml(content)}</code></pre>
        </div>
      `;
      applyHighlighting();
    }

    // EVIDENZIAZIONE SINTASSI
    function applyHighlighting() {
      if (window.hljs) {
        document.querySelectorAll("pre code").forEach(block => {
          hljs.highlightElement(block);
        });
      }
    }

    // DIAGRAMMI MERMAID
    function renderMermaidDiagrams() {
      if (window.mermaid) {
        const codeBlocks = document.querySelectorAll("pre code.language-mermaid, pre code.mermaid");
        codeBlocks.forEach((block, idx) => {
          const rawGraph = block.textContent;
          const parent = block.closest("pre");
          const div = document.createElement("div");
          div.className = "mermaid";
          div.id = `mermaid-${idx}`;
          div.textContent = rawGraph;
          parent.replaceWith(div);
        });
        try {
          mermaid.run();
        } catch (e) {
          console.warn("Mermaid error:", e);
        }
      }
    }

    // RICERCA GLOBALE MODAL
    function openSearchModal() {
      document.getElementById("search-overlay").classList.add("active");
      const input = document.getElementById("search-input");
      input.focus();
      input.select();
    }

    function closeSearchModal(e) {
      document.getElementById("search-overlay").classList.remove("active");
    }

    let searchTimeout = null;
    function handleSearch(q) {
      clearTimeout(searchTimeout);
      if (!q || q.trim().length < 2) {
        document.getElementById("search-results").innerHTML = `<div style="padding: 1.5rem; text-align: center; color: var(--text-muted); font-size: 0.9rem;">Digita almeno 2 caratteri per cercare...</div>`;
        return;
      }
      searchTimeout = setTimeout(async () => {
        try {
          const res = await fetch(`/api/search?q=${encodeURIComponent(q)}`);
          const results = await res.json();
          renderSearchResults(results, q);
        } catch (err) {
          console.error(err);
        }
      }, 250);
    }

    function renderSearchResults(results, q) {
      const container = document.getElementById("search-results");
      if (!results || results.length === 0) {
        container.innerHTML = `<div style="padding: 1.5rem; text-align: center; color: var(--text-muted); font-size: 0.9rem;">Nessun risultato trovato per "<strong>${escapeHtml(q)}</strong>"</div>`;
        return;
      }

      let html = "";
      results.forEach(res => {
        const isPy = res.path.endsWith(".py");
        const clickFn = isPy ? `loadPythonAPI('${res.path}')` : `loadDocument('${res.path}', 'markdown')`;
        html += `
          <div class="search-result-item" onclick="${clickFn}; closeSearchModal();">
            <div class="search-result-title">
              <span>${res.name}</span>
              <span class="nav-badge">${res.category}</span>
            </div>
            <div style="font-size: 0.75rem; color: var(--text-muted); font-family: monospace;">${res.path}</div>
            ${res.matches.map(m => `
              <div class="search-result-snippet">L${m.line_num}: ${highlightMatch(escapeHtml(m.line_content), q)}</div>
            `).join('')}
          </div>
        `;
      });

      container.innerHTML = html;
    }

    function highlightMatch(text, q) {
      const regex = new RegExp(`(${q.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')})`, 'gi');
      return text.replace(regex, '<span style="background: rgba(245, 158, 11, 0.3); color: #f59e0b; font-weight: bold;">$1</span>');
    }

    // UTILITIES
    function updateActiveNavItem(relPath) {
      document.querySelectorAll("#nav-tree .nav-item").forEach(el => el.classList.remove("active"));
      // Cerca l'elemento corrispondente
      const items = Array.from(document.querySelectorAll("#nav-tree .nav-item"));
      const match = items.find(el => el.getAttribute("onclick")?.includes(relPath));
      if (match) match.classList.add("active");
    }

    function copyCurrentContent() {
      if (currentRawContent) {
        navigator.clipboard.writeText(currentRawContent).then(() => {
          const btn = document.getElementById("btn-copy");
          const old = btn.innerText;
          btn.innerText = "✓ Copiato!";
          setTimeout(() => { btn.innerText = old; }, 1800);
        });
      }
    }

    function escapeHtml(str) {
      if (!str) return "";
      return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
    }

    function formatBytes(bytes) {
      if (!bytes) return "0 B";
      const k = 1024;
      const sizes = ["B", "KB", "MB"];
      const i = Math.floor(Math.log(bytes) / Math.log(k));
      return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + " " + sizes[i];
    }
  </script>
</body>
</html>
"""


def find_free_port(start_port: int = 8765, max_attempts: int = 50) -> int:
    """Trova una porta TCP libera a partire da start_port."""
    for port in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start_port


def run_web_server(port: int = 8765, open_browser: bool = True):
    """Avvia il server HTTP per la documentazione interattiva."""
    chosen_port = find_free_port(port)
    scanner = ProjectScanner(PROJECT_ROOT)

    def handler_factory(*args, **kwargs):
        return DocsHandler(*args, scanner=scanner, **kwargs)

    server = ThreadingHTTPServer(("127.0.0.1", chosen_port), handler_factory)
    url = f"http://127.0.0.1:{chosen_port}"

    print("=" * 70)
    print(f"🚀 CecioClaw — Server di Documentazione Interattivo Dinamico")
    print("=" * 70)
    print(f"📍 Indirizzo Web: {url}")
    print(f"📁 Progetto:      {PROJECT_ROOT}")
    print(f"⚡ Rilevamento:   100% DINAMICO IN TEMPO REALE (nessun file salvato)")
    print(f"⌨️  Premi Ctrl+C per arrestare il server")
    print("=" * 70)

    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n🛑 Arresto del server di documentazione in corso...")
    finally:
        server.server_close()
        print("✓ Server arrestato con successo.")


def run_cli_explorer():
    """Modalità interattiva da riga di comando con Rich."""
    try:
        from rich.console import Console
        from rich.table import Table
        from rich.panel import Panel
        from rich.markdown import Markdown
    except ImportError:
        print("La modalità CLI richiede la libreria 'rich'. Usa la modalità Web (senza parametri).")
        return

    console = Console()
    scanner = ProjectScanner(PROJECT_ROOT)
    stats = scanner.get_stats()

    console.print(Panel(
        f"[bold cyan]CecioClaw Interactive Docs (CLI Mode)[/bold cyan]\n"
        f"Documenti: [bold yellow]{stats['docs_count']}[/bold yellow] | "
        f"Tools: [bold green]{stats['tools_count']}[/bold green] | "
        f"Agenti: [bold magenta]{stats['agents_count']}[/bold magenta] | "
        f"Moduli Core: [bold blue]{stats['core_modules_count']}[/bold blue] "
        f"([dim]{stats['total_py_lines']} righe Python[/dim])",
        title="🤖 CecioClaw",
        border_style="cyan"
    ))

    tools = scanner.get_tools_catalog()
    table = Table(title="🛠️ Tools Dispatcher Rilevati al Volo", border_style="green")
    table.add_column("Tool", style="cyan", no_wrap=True)
    table.add_column("Classe Python", style="bold")
    table.add_column("Descrizione", style="white")
    table.add_column("Parametri", style="yellow")

    for t in tools:
        param_names = ", ".join(t.get("parameters", {}).get("properties", {}).keys()) or "-"
        desc = (t.get("description") or "").split("\n")[0][:60]
        table.add_row(t["name"], t["class_name"], desc, param_names)

    console.print(table)
    console.print("\n[dim]Per l'esperienza interattiva completa con ricerca e diagrammi Mermaid, avvia senza '--cli'.[/dim]\n")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Server di Documentazione Interattiva CecioClaw")
    parser.add_argument("--port", type=int, default=8765, help="Porta TCP su cui avviare il server (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Non aprire automaticamente il browser all'avvio")
    parser.add_argument("--cli", action="store_true", help="Avvia l'esploratore interattivo da terminale (richiede rich)")


    args = parser.parse_args()

    if args.cli:
        run_cli_explorer()
    else:
        run_web_server(port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
