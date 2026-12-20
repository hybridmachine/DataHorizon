# SPDX-License-Identifier: GPL-3.0-only
"""Run against only the relocated installed SDK/service, from a neutral directory."""
import hashlib
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0,sys.argv[1])
import datahorizon.client
from datahorizon.client import LocalService
assert Path(datahorizon.client.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
with tempfile.TemporaryDirectory() as temp,LocalService() as client,client.open(Path(temp)/'installed.dhwb',create=True) as book:
    book.set_localized(1,1,'1.234,50','number','de_DE');book.set(1,2,'=A1*2');assert book.read(r2=1,c2=2)['cells'][1]['value']==2469
    book.set(1,1,'10');assert book.read(r2=1,c2=2)['cells'][1]['value']==20
    book.set_metadata('presentation','default',{});book.declare_list('Rows',r1=1,r2=1,c1=1,c2=2,header=False)
    assert book.refresh()['format_version']==9 and book.metadata()['objects']
    assert book.copy_records('Rows')['rows']
    calc=book.calculate(r2=1,c2=2)
    while calc['status']=='running':time.sleep(.01);calc=book.calculation(calc['job_id'])
    assert calc['status']=='completed';book.calculation(calc['job_id'],'release')
    job=book.create_job();identifier=job['job_id'];book.operation_job(identifier,'append',cells=[dict(row=2,col=1,source='2024-02-29',kind='date')]);job=book.operation_job(identifier,'seal');job=book.operation_job(identifier,'start',expected_state=book.state,plan_digest=job['plan_digest'])
    while job['status']=='running':time.sleep(.01);job=book.operation_job(identifier)
    assert job['status']=='completed' and job['batches'][0]['receipt']['outcome']=='committed';book.refresh();assert book.read(r1=2,r2=2,c2=1)['cells'][0]['value_kind']=='date';book.operation_job(identifier,'release')

    # An isolated installed service must carry the current native catalog,
    # receipts and calculated inputs across a copy without importing source modules.
    receipt = book.set_fixed_array(1, 3, 3, 3, "=SEQUENCE(3)")
    backup = Path(temp) / "native copy.dhwb"
    copy = book.snapshot(backup)
    assert copy == {"path": str(backup.resolve()), "outcome": "committed"}
    report = client.inspect_native(backup)
    assert report["format_version"] == 17 and report["inputs"]["inputs_valid"]
    book.set(1, 1, "21")
    with client.open(backup, readonly=True) as restored:
        assert restored.outcome(receipt["operation_id"]) == receipt
        assert restored.copy_records("Rows")["rows"][0][1]["value"] == 20
        child = restored.read(r1=3, c1=3, r2=3, c2=3)
        assert child["fixed_arrays"] == [[1, 3, 3, 3]] and child["cells"][0]["value"] == 3
        journal = backup.with_name(backup.name + "-journal")
        try:
            restored.export_spreadsheet_file(journal, format="xlsx", overwrite=True)
        except ValueError as error:
            assert "recovery files" in str(error)
        else:
            raise AssertionError("Installed SDK accepted a SQLite recovery destination")
        assert not journal.exists()
        output = backup.with_suffix(".xlsx")
        written = restored.export_spreadsheet_file(output)
        assert written["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert book.read(r1=1, c1=2, r2=1, c2=2)["cells"][0]["value"] == 42

# The installed service must be able to spawn a worker under its own interpreter.
# Only this synthetic module is approved, through the owning process.
owner = LocalService(owner_channel=True)
with owner as client, tempfile.TemporaryDirectory() as temp, client.open(Path(temp)/"sql.dhwb", create=True) as book:
    book.create_table("Items", [dict(name="qty", type="integer", required=True)])
    book.insert_records("Items", [dict(qty=2)])
    sql = "UPDATE Items SET qty = qty + 1 RETURNING qty"
    preview = book.sql_preview(sql)
    assert preview["returning"]["rows"] == [[3]]
    receipt = book.sql_execute(sql, review_digest=preview["review_digest"])
    assert receipt["outcome"] == "committed" and receipt["returning"]["rows"] == [[3]]
    book.save_module("inventory",
                     "def double(ctx):\n"
                     "    ctx.sql('UPDATE Items SET qty = qty * 2')\n"
                     "    return ctx.sql('SELECT qty FROM Items')['rows'][0][0]\n",
                     [dict(name="double", parameters=[], result=dict(type="integer", nullable=False))],
                     fingerprint=book.code()["fingerprint"])
    code = book.code()
    assert not code["approved"]
    owner.approve(code["activation_key"])
    deadline = time.monotonic() + 5
    while not book.code()["approved"]:
        if time.monotonic() >= deadline:
            raise RuntimeError("Installed service did not acknowledge workbook approval")
        time.sleep(0.02)
    result = book.run_macro("inventory", "double", fingerprint=code["fingerprint"])
    assert result["outcome"] == "committed" and result["macro_result"] == 6
    assert book.sql_preview(sql)["returning"]["rows"] == [[7]]
    book.apply("undo")
    assert book.sql_preview(sql)["returning"]["rows"] == [[4]]
print("Installed SDK and service passed calculation, records, conversion, jobs, v17 recovery, protected export, SQL and macros")
