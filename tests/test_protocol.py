"""Offline tests. No vendor application, network or real model required."""

import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from lxml import etree as E
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from romax_mcp import core as c
from romax_mcp.rexs import Train, describe, make
from romax_mcp.server import romax_import, romax_pipeline, romax_read

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = json.loads((ROOT / "examples/single-stage.json").read_text("utf8"))
XML = b"""<ParametricModification file="ignored.rnx"><Case name="Input">
<Variable name="power" value="1200" type="float" unit="power"/>
<Action name="runStaticAnalysis" priority="1"/>
<Result name="forceA" value="88" unit="force"/>
</Case></ParametricModification>"""


class Unit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ,
            ROMAX_WORKSPACE=tmp.name,
            ROMAX_INSTALL=tmp.name,
            ROMAX_ENABLE_DESKTOP="0",
        )
        env.start()
        self.addCleanup(env.stop)

    @unittest.skipUnless(os.name == "nt", "WPF dependency on Windows")
    def test_child_env(self):
        os.environ.pop("WINDIR", None)
        self.assertEqual(c.native_environment()["WINDIR"], os.environ["SYSTEMROOT"])
        self.assertNotIn("WINDIR", os.environ)

    def test_static_response_incomplete(self):
        root = E.fromstring(XML)
        reply = deepcopy(root)
        reply.find(".//Result").set("value", "nil")
        report = c.summarize(root, reply)
        self.assertFalse(report["ok"])
        self.assertIn("Missing or invalid result", report["errors"])

    def test_zero_support(self):
        root, _ = make(Train.model_validate(SAMPLE))
        for attr in root.findall(
            "components/component[@type='concept_bearing']/attribute"
        ):
            if attr.get("id").endswith("_stiffness"):
                attr.text = "0"
        self.assertEqual(len(describe(root)["warnings"]), 4)

    def test_copy_inputs(self):
        root = E.fromstring(XML)
        out, inputs = c.control(root, {"0": 1600})
        self.assertIsNone(out.get("file"))
        self.assertEqual(inputs[0]["value"], 1600)
        self.assertEqual(out.find(".//Result").get("value"), "nil")
        self.assertEqual(root.find(".//Variable").get("value"), "1200")

    def test_disallow_unlisted(self):
        for key in ["save", "arbitrary", "generateXLSXReport:outputFile:"]:
            with self.assertRaises(ValueError):
                c.control(E.fromstring(XML.replace(b"runStaticAnalysis", key.encode())))
        for patch_ in ({"2": 0}, {"0": float("inf")}):
            with self.assertRaises(ValueError):
                c.control(E.fromstring(XML), patch_)

    def test_echo(self):
        a = E.fromstring(XML)
        self.assertTrue(c.summarize(a, a)["ok"])
        for attr in ("file", "name", "value"):
            b = deepcopy(a)
            if attr == "file":
                b.set(attr, "wrong")
            else:
                b.find(".//Variable").set(attr, "5")
            self.assertFalse(c.summarize(a, b)["ok"])

    def test_missing(self):
        a = E.fromstring(XML)
        for val in ["nil", "", "-Inf", "NaN", "null", "1e999", "error"]:
            b = deepcopy(a)
            b.find(".//Result").set("value", val)
            self.assertFalse(c.summarize(a, b)["ok"])
        del b[0][-1]
        self.assertFalse(c.summarize(a, b)["ok"])

    def test_exceptions(self):
        a = E.fromstring(XML)
        for severity, ok in [("失败", False), ("Warning", True), ("unexpected", False)]:
            b = deepcopy(a)
            E.SubElement(E.SubElement(b, "Exceptions"), "Exception", Severity=severity)
            self.assertEqual(c.summarize(a, b)["ok"], ok)

    def test_bounds(self):
        for path in [
            "../escaped.json",
            "C:/private.json",
            "/private.json",
            r"\\host\share\a.json",
            "a:stream.json",
        ]:
            with self.assertRaises(ValueError):
                c.source(path, ".json")
        (self.root / "a.json").write_text("12345")
        self.assertEqual(romax_read("a.json", 1, 3), {"text": "234", "next_offset": 4})
        with self.assertRaises(ValueError):
            c.source("a.json", ".xml")

    def test_entities(self):
        f = self.root / "a.xml"
        f.write_text('<!DOCTYPE x [<!ENTITY foo "bar">]><x>&foo;</x>')
        with self.assertRaises(ValueError):
            c.read_xml(f)

    def test_rexs(self):
        a, b = make(Train.model_validate(SAMPLE))
        self.assertEqual(b[0]["centre_mm"], 80)
        self.assertEqual(describe(a)["counts"]["concept_bearing"], 4)
        a.find("relations/relation/ref").set("id", "999")
        with self.assertRaises(ValueError):
            describe(a)

    def test_recipe_validation(self):
        for field, value in [("x", -1), ("teeth", [0, 10]), ("mn", float("nan"))]:
            t = deepcopy(SAMPLE)
            t["pairs"][0][field] = value
            with self.assertRaises(ValueError):
                make(Train.model_validate(t))
        with self.assertRaises(ValueError):
            romax_pipeline()
        with self.assertRaises(RuntimeError):
            romax_import("new.rexs")

    def test_failed_desktop_exit_after_save(self):
        (self.root / "test.rexs").write_bytes(
            E.tostring(make(Train.model_validate(SAMPLE))[0])
        )
        folder = self.root / "import"
        folder.mkdir()
        (folder / "assembly.rnx").write_bytes(b"stub")
        with (
            patch.dict(os.environ, ROMAX_ENABLE_DESKTOP="1"),
            patch("romax_mcp.desktop.job", return_value=folder),
            patch("romax_mcp.desktop.lock"),
            patch("romax_mcp.desktop.exe"),
            patch("romax_mcp.desktop.native_environment"),
            patch("romax_mcp.desktop.subprocess.Popen") as launch,
            patch("romax_mcp.desktop.subprocess.run") as worker,
        ):
            launch.return_value.pid = 100
            launch.return_value.wait.return_value = 7
            worker.return_value.returncode = 0
            result = romax_import("test.rexs")
        self.assertFalse(result["ok"])
        self.assertEqual(result["exit_code"], 7)
        self.assertNotIn("model", result)

    def test_missing_bearing(self):
        empty = {
            "ok": True,
            "results": [
                {
                    "value": "SSDShaftAssembly{'/Unit/x'} SSDShaftAssembly{'/Unit/y'} SSDConceptHelicalGearSet{'/Unit/z'}"
                }
            ],
        }
        with (
            patch(
                "romax_mcp.server.convert",
                return_value={"ok": True, "model": "fake.rnx"},
            ),
            patch(
                "romax_mcp.server.romax_parts",
                side_effect=[empty, {"folder": "audit", "ok": True, "results": []}],
            ),
        ):
            r = romax_pipeline(Train.model_validate(SAMPLE))
            self.assertFalse(r["ok"])
            self.assertEqual(len(r["missing"]), 8)


class Integration(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = StdioServerParameters(
                command=sys.executable,
                args=[str(ROOT / "run_server.py")],
                env={"ROMAX_INSTALL": tmp, "ROMAX_WORKSPACE": tmp, "PYTHONUTF8": "1"},
            )
            async with stdio_client(p) as (rx, tx), ClientSession(rx, tx) as s:
                await s.initialize()
                self.assertIn(
                    "romax_pipeline", {x.name for x in (await s.list_tools()).tools}
                )
                d = await s.call_tool("romax_design", {"train": SAMPLE})
                self.assertFalse(d.isError)
                r = await s.call_tool(
                    "romax_rexs",
                    {
                        "file": (d.structuredContent or json.loads(d.content[0].text))[
                            "file"
                        ]
                    },
                )
                self.assertEqual(
                    (r.structuredContent or json.loads(r.content[0].text))["counts"][
                        "shaft"
                    ],
                    2,
                )
                denied = await s.call_tool("romax_read", {"file": "../outside.json"})
                self.assertTrue(denied.isError)
