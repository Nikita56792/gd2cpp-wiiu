"""AST checks for source constructs known to lose semantics in the Wii U backend.

The checks complement the C++ build. They cannot establish complete coverage
of dynamic calls or prove that the generated program behaves like Godot.
"""
from __future__ import annotations

from pathlib import Path
import re


UNIMPLEMENTED_METHODS = {
    "create_tween", "set_shader_parameter", "set_deferred", "set_process",
    "set_physics_process",
}
AWAIT_VALUE_STATEMENT = re.compile(
    r"^(return\s+|(?:var\s+[A-Za-z_]\w*(?:\s*:\s*[^=\s]+)?\s*:?=|"
    r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\s*=)\s*)await\b(.+)$"
)

IMPLEMENTED_STATIC_METHODS = {
    "FileAccess": {"open", "file_exists", "dir_exists"},
    "DirAccess": {"open", "dir_exists_absolute", "remove_absolute", "make_dir_absolute"},
    "JSON": {"parse_string", "stringify"},
    "ProjectSettings": {"get_setting"},
    "AudioServer": {"get_bus_count", "get_bus_index", "get_bus_volume_db", "set_bus_volume_db",
                    "set_bus_mute", "is_bus_mute", "get_property_list", "get_bus_effect"},
}


def check_scripts(paths: list[Path]) -> list[str]:
    try:
        from gdtoolkit.parser import parser
        from lark import Token, Tree
    except ImportError as error:
        raise RuntimeError("Strict mode needs gdtoolkit 4.5.0. Install it with python -m pip install gdtoolkit==4.5.0.") from error

    def member(node):
        if isinstance(node, Tree) and node.data == "getattr" and len(node.children) >= 3:
            return node.children[0], str(node.children[-1])
        return None, ""

    def unwrap(node):
        while (isinstance(node, Tree) and node.data in {"expr", "par_expr"}
               and len(node.children) == 1):
            node = node.children[0]
        return node

    diagnostics = []
    for path in paths:
        source = path.read_text(encoding="utf-8")
        try:
            tree = parser.parse(source, gather_metadata=True)
        except Exception as error:
            diagnostics.append(f"{path}: {error}")
            continue

        signals = {
            str(node.children[0]): len(node.children[1].children) if len(node.children) > 1 else 0
            for node in tree.find_data("signal_stmt") if node.children
        }
        local_functions = {
            str(node.children[0]) for node in tree.find_data("func_header") if node.children
        }
        lines = source.splitlines()
        statement_awaits = {
            id(value) for statement in tree.find_data("expr_stmt")
            for value in statement.children
            if isinstance(value, Tree) and value.data == "await_expr"
        }
        for statement in tree.find_data("expr_stmt"):
            for expression in statement.children:
                if (isinstance(expression, Tree) and expression.data == "expr" and
                        len(expression.children) == 1 and isinstance(expression.children[0], Tree) and
                        expression.children[0].data == "await_expr"):
                    statement_awaits.add(id(expression.children[0]))
        value_awaits = set()
        for kind in ("return_stmt", "assnmnt_expr", "func_var_assigned",
                     "func_var_typed_assgnd", "func_var_inf"):
            for statement in tree.find_data(kind):
                if not statement.children:
                    continue
                rhs = statement.children[-1]
                if isinstance(rhs, Tree) and rhs.data == "expr" and len(rhs.children) == 1:
                    rhs = rhs.children[0]
                if isinstance(rhs, Tree) and rhs.data == "await_expr":
                    value_awaits.add(id(rhs))
        for node in tree.iter_subtrees_topdown():
            kind = str(node.data)
            message = ""
            if kind in {"getattr_call", "standalone_call"} and node.children:
                callee = node.children[0]
                receiver, method = member(callee)
                if kind == "standalone_call":
                    method = str(callee)
                if method in UNIMPLEMENTED_METHODS:
                    message = f"{method} is a stub in the runtime"
                elif isinstance(receiver, Token):
                    service = str(receiver)
                    if service in IMPLEMENTED_STATIC_METHODS and method not in IMPLEMENTED_STATIC_METHODS[service]:
                        message = f"{receiver}.{method} needs an engine adapter"
            elif kind == "await_expr" and len(node.children) == 2:
                awaited = unwrap(node.children[1])
                receiver, name = member(awaited)
                if id(node) not in statement_awaits:
                    line = lines[node.meta.line - 1].strip()
                    standalone = isinstance(awaited, Tree) and awaited.data == "standalone_call"
                    if (id(node) not in value_awaits or not AWAIT_VALUE_STATEMENT.match(line)
                            or node.meta.line != node.meta.end_line):
                        message = "awaited value must be the full initializer, assignment, or return"
                    elif isinstance(awaited, Token) and signals.get(str(awaited), 0) > 0:
                        pass
                    elif not standalone or str(awaited.children[0]) not in local_functions:
                        message = "awaited value needs a local method or a declared signal with arguments"
                elif name == "timeout" and isinstance(receiver, Tree) and receiver.data == "getattr_call":
                    timer, method = member(receiver.children[0])
                    options = receiver.children[1:]
                    if method != "create_timer":
                        message = "timeout receiver has no timer adapter"
                    elif not 1 <= len(options) <= 4:
                        message = "create_timer expects a delay and up to three options"
                    elif len(options) >= 3 and str(options[2]) != "false":
                        message = "physics timers need a fixed-step scene tree"
                elif name == "physics_frame":
                    message = "physics_frame needs a fixed-step scene tree"
                elif name == "process_frame" and not (
                    isinstance(receiver, Tree) and receiver.data == "standalone_call"
                    and len(receiver.children) == 1 and str(receiver.children[0]) == "get_tree"
                ):
                    message = "process_frame requires the current scene tree"
                elif not (
                    isinstance(awaited, Tree) and awaited.data in {"standalone_call", "getattr_call", "getattr"}
                ) and str(awaited) not in signals:
                    message = "awaited expression needs a suspension adapter"
            if message:
                diagnostics.append(f"{path}:{node.meta.line}:{node.meta.column}: {message}")
    return diagnostics
