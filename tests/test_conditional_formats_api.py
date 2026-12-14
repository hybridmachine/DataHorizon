# SPDX-License-Identifier: GPL-3.0-only
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from datahorizon.client import APIError, LocalService
from datahorizon.service import openapi, CAPABILITIES


class ConditionalApi(unittest.TestCase):
    def test_contract_and_receipts(self):
        spec = openapi()
        self.assertIn("/v1/workbooks/{workbook}/conditional-formats",spec["paths"])
        self.assertTrue(CAPABILITIES["conditional_formatting"])
        with tempfile.TemporaryDirectory() as temp, LocalService() as client:
            path = Path(temp)/"test.dhwb"
            book = client.open(path,create=True)
            state = book.state
            receipt = book.set_conditional_format([[1,1,3,1]], "containsBlanks",style={"bold":True})
            rid = receipt["conditional_format"]["id"]
            self.assertTrue(book.read()["cells"][0]["effective_style"]["bold"])
            self.assertEqual(book.conditional_formats(row=1,col=1)["rules"][0]["id"],rid)
            with self.assertRaises(APIError) as exc:
                client.request(book.base+"/conditional-formats",{"expected_state":state})
            self.assertEqual(exc.exception.body["code"],"STALE_STATE")
            self.assertEqual(book.conditional_formats("Sheet1",r1=5,c1=1,r2=5,c2=2)["rules"],[])
            self.assertEqual(client.request(book.base+"/operations/"+receipt["operation_id"])["conditional_format"]["id"],rid)
            book.reorder_conditional_formats([rid])
            book.delete_conditional_format(id=rid)
            self.assertFalse(book.conditional_formats()["rules"])
            book.apply("undo")
            book.close()
            ro = client.open(path,readonly=True)
            self.assertEqual(ro.conditional_formats()["rules"][0]["id"],rid)
            with self.assertRaises(APIError):
                ro.delete_conditional_format(id=rid)
            ro.close()

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"cli.dhwb"
            with LocalService() as client:
                client.open(path,create=True).close()
            def run(command,data=None):
                args = [sys.executable,"-m","datahorizon.cli",str(path),command]
                if data is not None:
                    args.append("--json-stdin")
                p = subprocess.run(args,input=json.dumps(data),text=True,capture_output=True,timeout=30)
                self.assertEqual(p.returncode,0,p.stderr)
                return json.loads(p.stdout)
            run("conditional-format-set",dict(type="dataBar",ranges=[[1,1,3,1]]))
            rid = run("conditional-formats")["rules"][0]["id"]
            run("conditional-format-reorder",dict(ids=[rid]))
            run("conditional-format-delete",dict(id=rid))
            self.assertEqual(run("conditional-formats")["rules"],[])

    def test_offscreen_pending_and_required_current(self):
        import threading
        from unittest.mock import patch
        from datahorizon import calculation_worker
        from datahorizon.service import Service
        from datahorizon.client import Client

        service = Service(0)
        thread = threading.Thread(target=service.serve_forever,daemon=True)
        thread.start()
        release = threading.Event()
        def delayed(fn):
            def invoke(*args,**kwargs):
                release.wait(10)
                return fn(*args,**kwargs)
            return invoke
        try:
            client = Client(f"http://127.0.0.1:{service.server_port}",service.token)
            with tempfile.TemporaryDirectory() as tmp, client.open(Path(tmp)/"pending.dhwb",create=True) as book:
                book.apply("edit",cells=[dict(row=1,col=1,source="10"),dict(row=100,col=1,source="=A1*2")])
                book.set_conditional_format([[1,1,1,1]],"expression",formula1="=$A$100>50",style={"bold":True})
                self.assertTrue(book.wait_for_calculation(timeout=5)["completed"])
                with (patch.object(calculation_worker,"evaluate_rectangle",delayed(calculation_worker.evaluate_rectangle)),
                      patch.object(calculation_worker,"evaluate_page",delayed(calculation_worker.evaluate_page))):
                    try:
                        book.set(1,1,"30")
                        pending = book.read(r2=1,c2=1,calculation="cached")["cells"][0]
                        self.assertEqual(pending["value"],30)
                        self.assertEqual(pending["conditional_format"]["status"],"pending")
                        self.assertNotIn("bold",pending.get("effective_style",{}))
                        timer = threading.Timer(0.1,release.set)
                        timer.start()
                        cell = book.read(r2=1,c2=1)["cells"][0]
                        self.assertTrue(cell["effective_style"]["bold"])
                    finally:
                        release.set()
        finally:
            service.shutdown()
            thread.join(timeout=5)
            service.server_close()
