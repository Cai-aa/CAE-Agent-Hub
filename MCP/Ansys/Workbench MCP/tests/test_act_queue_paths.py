"""Regression checks for ACT installations launched with another client's paths."""
import ast
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


MAIN = Path(__file__).resolve().parents[1] / "workbench_plugin" / "main.py"


def resolve_paths(folder):
    # Exercise real initialization without loading Ansys or starting timers.
    nodes = []
    for node in ast.parse(MAIN.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef) and node.name == "_mkdirs":
            break
        nodes.append(node)
    namespace = {"__file__": str(folder / "main.py")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(MAIN), "exec"), namespace)
    return namespace


class ActQueuePathsTests(unittest.TestCase):
    def test_installed_config_overrides_inherited_launcher_paths(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            folder = Path(tmp)
            root = folder / "canonical-repo"
            queue = folder / "shared-queue"
            (root / "workbench_plugin").mkdir(parents=True)
            (root / "workbench_plugin" / "mechanical_queue_processor.py").touch()
            (folder / "workbench_mcp_paths.env").write_text(
                "# Shared by the ACT plugin and MCP server\n"
                "WORKBENCH_MCP_ROOT=" + str(root) + "\n"
                'WORKBENCH_MCP_QUEUE_ROOT="' + str(queue) + '"\n'
                "UNRELATED_SETTING=must-not-be-loaded\n",
                encoding="utf-8",
            )
            os.environ["WORKBENCH_MCP_ROOT"] = str(folder / "old-client")
            os.environ["WORKBENCH_MCP_QUEUE_ROOT"] = str(folder / "old-queue")
            os.environ.pop("UNRELATED_SETTING", None)
            state = resolve_paths(folder)
            self.assertEqual(state["_QUEUE_ROOT"], str(queue))
            self.assertEqual(state["_REQUEST_DIR"], str(queue / "requests"))
            self.assertEqual(state["_QUEUE_PROCESSOR_PATH"], str(root / "workbench_plugin" / "mechanical_queue_processor.py"))
            self.assertEqual(os.environ["WORKBENCH_MCP_QUEUE_ROOT"], str(queue))
            self.assertNotIn("UNRELATED_SETTING", os.environ)

    def test_without_config_preserves_environment(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            folder = Path(tmp)
            os.environ["WORKBENCH_MCP_ROOT"] = str(folder / "repo")
            os.environ["WORKBENCH_MCP_QUEUE_ROOT"] = str(folder / "queue")
            state = resolve_paths(folder)
            self.assertEqual(state["_PROJECT_ROOT"], str(folder / "repo"))
            self.assertEqual(state["_QUEUE_ROOT"], str(folder / "queue"))

    def test_relative_queue_and_adjacent_installed_scripts(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            folder = Path(tmp)
            (folder / "mechanical_queue_processor.py").touch()
            (folder / "workbench_mcp_paths.env").write_text(
                "WORKBENCH_MCP_ROOT=missing-repo\nWORKBENCH_MCP_QUEUE_ROOT=queue\n",
                encoding="utf-8",
            )
            state = resolve_paths(folder)
            self.assertEqual(state["_QUEUE_ROOT"], str(folder / "queue"))
            self.assertEqual(state["_QUEUE_PROCESSOR_PATH"], str(folder / "mechanical_queue_processor.py"))


class ActQueueContextTests(unittest.TestCase):
    def guards(self, api):
        names = {"_is_mechanical_context", "process_mcp_queue", "start_auto_queue_timer"}
        nodes = [node for node in ast.parse(MAIN.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
        namespace = {"ExtAPI": api, "_debug_log": mock.Mock()}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(MAIN), "exec"), namespace)
        return namespace

    def test_workbench_cannot_consume_mechanical_queue(self):
        state = self.guards(SimpleNamespace(Context="Project"))
        state["start_auto_queue_timer"]()
        with self.assertRaisesRegex(RuntimeError, "inside Mechanical"):
            state["process_mcp_queue"]()

    def test_mechanical_context_is_recognized(self):
        self.assertTrue(self.guards(SimpleNamespace(Context="Mechanical"))["_is_mechanical_context"]())

    def test_missing_context_does_not_start_timer(self):
        state = self.guards(SimpleNamespace())
        self.assertFalse(state["_is_mechanical_context"]())
        state["start_auto_queue_timer"]()


if __name__ == "__main__":
    unittest.main()
