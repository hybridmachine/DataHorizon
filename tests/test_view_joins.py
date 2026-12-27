# SPDX-License-Identifier: GPL-3.0-only
"""What the wizard says about a join: suggestions, repeated rows, keys that cannot match, and the preview of its steps."""

from collections import Counter, defaultdict
from contextlib import closing
import random
import threading
import time
import unittest
from unittest import mock

from datahorizon import query_jobs, saved_views, view_joins, view_steps
from datahorizon.engine import EngineError
from datahorizon.relational_export import export_query
from test_format_v9 import mutate
from test_view_reads import ReadCase
from test_view_steps import CATALOG, VALUES, filled


class CountTests(unittest.TestCase):
    def test_the_counts_agree_with_the_join_itself(self):
        """Compare the grouped counts with every row that SQLite joins, over columns of every affinity and collation."""
        rnd, identity, seen = random.Random(7), dict(Sales="_row", People="_row", Orders="_dh_row_id", Places="x y"), Counter()
        for turn in range(400):
            with closing(filled(rnd)) as db:
                db.execute('UPDATE Raw SET "x y"=rowid')
                for table in ("Sales", "People", "Orders", "Raw"):  # Few values, so that many of them repeat.
                    few = rnd.sample(["'a'", "'A'", "5", "5.0", "'5'", "'5.0'", "NULL", *rnd.sample(VALUES, 2)], 5)
                    for row in range(1, 12):
                        db.execute(f"UPDATE {table} SET Code={rnd.choice(few)} WHERE rowid={row}")
                data = [dict(relation=rnd.choice(list(identity))) for _ in range(rnd.randint(2, 3))]
                aliases = [f"t{index}" for index in range(len(data))]
                for item, alias in zip(data, aliases):
                    item["alias"] = alias
                joins = []
                for index in range(1, len(data)):
                    keys = []
                    for _ in range(rnd.choice([1, 1, 2])):
                        def column(at):
                            names = [entry["name"] for entry in CATALOG[data[at]["relation"].lower()]["columns"]]
                            return dict(of=aliases[at], column="Code" if rnd.random() < .7 else rnd.choice(names))
                        pair = [column(rnd.randrange(index)), column(index)]
                        rnd.shuffle(pair)
                        keys.append(dict(zip(("left", "right"), pair)))
                    joins.append(dict(keep=rnd.choice(["matching", "all_left"]), keys=keys))
                steps = view_steps.normalize(dict(data=data, joins=joins, columns=[dict(value=dict(total="count"))]), CATALOG)
                for index, join in enumerate(steps["joins"]):
                    found = view_joins._check(steps, index, lambda sql: db.execute(sql).fetchall())
                    ids = [f'{alias}."{identity[item["relation"]]}"' for alias, item in zip(aliases, data)][:index + 2]
                    missing = [" OR ".join(f'{key[side]["of"]}."{key[side]["column"]}" IS NULL' for key in join["keys"] for side in ("left", "right")
                                           if (key[side]["of"] == aliases[index + 1]) == new) for new in (False, True)]
                    prefix, own = " ".join(view_steps.joined(steps, index + 1)), f"FROM {data[index + 1]['relation']} {aliases[index + 1]}"
                    every = [Counter(dict.fromkeys(db.execute(f"SELECT {','.join(columns)} {clause}"), 0))
                             for columns, clause in ((ids[:-1], prefix), (ids[-1:], own))]
                    matches = [defaultdict(set), defaultdict(set)]
                    for row in db.execute(f"SELECT {','.join(ids)} {prefix} JOIN {own[5:]} ON {view_steps.on(join['keys'])}"):
                        matches[0][row[:-1]].add(row[-1:])
                        matches[1][row[-1:]].add(row[:-1])
                    for side, rows, matched, clause, empty in zip(("left", "right"), every, matches, (prefix, own), missing):
                        repeated = [frozenset(others) for others in matched.values() if len(others) > 1]
                        self.assertEqual(found[side], dict(
                            rows=len(rows), without_key=db.execute(f"SELECT count(*) {clause} WHERE {empty}").fetchone()[0],
                            unmatched=len(rows) - len(matched), repeated=len(repeated), repeated_keys=len(set(repeated))), (steps, side))
                    kinds = {warning["kind"] for warning in found["warnings"]}
                    self.assertEqual("right_repeats" in kinds, found["left"]["repeated"] > 0)
                    seen.update(kinds or ["fine"])
        self.assertGreater(min(seen[kind] for kind in ("right_repeats", "types", "no_match", "fine")), 10, seen)


def join(left, right, *keys, **options):
    """Return two entries of data and the join between them. A key is one name, or the names of both sides."""
    pairs = [(key, key) if isinstance(key, str) else key for key in keys]
    return dict(data=[dict(relation=left), dict(relation=right)], joins=[dict(options, keys=[
        dict(left=dict(of=left, column=one), right=dict(of=right, column=other)) for one, other in pairs])])


class WizardCase(ReadCase):
    def ask(self, **request):
        """Start a job of the wizard and return its ID."""
        self.count += 1
        self.jobs.start(dict(job_id=f"w{self.count}", expected_state=self.book.state(), **request))
        return f"w{self.count}"

    def answer(self, **request):
        return self.jobs.access(self.finish(self.ask(**request)))["result"]

    def check(self, steps):
        return self.answer(join_check=steps)["joins"]

    def said(self, steps):
        return [(warning["kind"], warning["message"]) for found in self.check(steps) for warning in found["warnings"]]

    def sheets(self):
        """Sales with a repeated customer, an error, a blank and a text key; Customers with a repeated Id."""
        self.edit([["CustomerId", "Item", "Total"], ["1", "a", "5"], ["1", "b", "=2+3"], ["2", "c", "7"], ["#N/A", "d", "9"], ["", "e", "1"], ["'3", "f", "2"]])
        self.edit([["Id", "Name", "Total"], ["1", "Ann", "10"], ["2", "Bo", "20"], ["2", "Bob", "30"], ["3", "Cy", "40"], ["#N/A", "x", "0"]], 1, 11)
        self.source("Sales", "Sheet1!A1:C7")
        self.source("Customers", "Sheet1!K1:M6")


class CheckTests(WizardCase):
    def test_joins_of_many_sources_and_views_are_checked(self):
        """SQLite 3.54.0 and 3.54.1 allow at most 1,000 cursors in a statement with a WITH query, and copy it for every use."""
        self.sheets()
        self.view("Pairs", "SELECT a.Id, a.Name, b.Total FROM Customers a JOIN Customers b ON b._row = a._row")
        for relation, count in (("Customers", 2), ("Customers", 12), ("Pairs", 6)):
            with self.subTest(relation=relation, count=count):
                data = [dict(relation=relation, alias=f"t{at}") for at in range(count)]
                joins = [dict(keys=[dict(left=dict(of=f"t{at}", column="Name"), right=dict(of=f"t{at + 1}", column="Name"))]) for at in range(count - 1)]
                found = self.check(dict(data=data, joins=joins))
                self.assertEqual([(each["known"], each["left"]["rows"], each["left"]["unmatched"], each["warnings"]) for each in found], [(True, 5, 0, [])] * (count - 1))

    def test_rows_that_a_join_repeats_in_numbers_a_person_understands(self):
        self.sheets()
        steps = join("Sales", "Customers", ("CustomerId", "Id"))
        (found,) = self.check(steps)
        self.assertEqual(found["left"], dict(rows=6, without_key=2, unmatched=3, repeated=1, repeated_keys=1))
        self.assertEqual(found["right"], dict(rows=5, without_key=1, unmatched=2, repeated=1, repeated_keys=1))
        repeats = ("right_repeats", "1 value of Id appears more than once in Customers. 1 row of Sales matches more than one row there, so totals can count it more than once")
        types = ("types", "1 row of Sales has a value of CustomerId that is a number on one side of the join and text on the other, such as 3. Such values never match")
        self.assertEqual(self.said(steps), [repeats, types])
        # A customer with several sales counts twice only in totals over Customers.
        for total, more in ((dict(total="sum", value=dict(of="Sales", column="Total")), []), (dict(total="count"), []), (dict(expression="sum(Customers.Total)/2"), [
                ("left_repeats", "1 row of Customers matches more than one row of Sales, so a total over Customers counts it more than once")])):
            self.assertEqual(self.said(dict(steps, columns=[dict(value=total)])), [repeats, *more, types])
        # The smallest value, and a total of different values, stay as they are when a row comes twice.
        for total in (dict(total="max", value=dict(of="Customers", column="Total")), dict(total="count", value=dict(of="Customers", column="Name"), distinct=True), dict(expression="min(Customers.Total)+1")):
            self.assertEqual(self.said(dict(steps, columns=[dict(value=total)])), [(repeats[0], repeats[1].partition(", so totals")[0]), types])
        # It is about the present data.
        self.edit([["4"]], 4, 11)
        self.edit([["3"]], 7, 1)
        self.assertEqual(self.said(steps), [])
        self.edit([["1"]], 4, 11)
        self.assertIn("2 rows of Sales match more than one row there, so totals can count them", self.said(steps)[0][1])

    def test_keys_that_never_match(self):
        self.sheets()
        self.assertEqual(self.said(join("Sales", "Customers", ("CustomerId", "Name"))),
                         [("no_match", "No row of Sales matches a row of Customers")])
        self.assertEqual(self.said(join("Sales", "Customers", ("Total", "Name"))),
                         [("no_match", "No row of Sales matches a row of Customers. Total holds numbers and Name holds text")])
        self.edit([["'1"], ["'2"], ["'2"], ["'9"], ["'9"]], 2, 11)
        self.assertEqual(self.said(join("Sales", "Customers", ("CustomerId", "Id"))), [
            ("types", "3 rows of Sales have a value of CustomerId that is a number on one side of the join and text on the other, such as 1. Such values never match. No row matches")])

    def test_a_table_with_text_matches_numbers_of_a_sheet(self):
        """There SQLite converts the numbers, so the check must not warn."""
        self.sheets()
        mutate(self.book, action="table_create", name="People", columns=[{"name": "Id"}])
        mutate(self.book, action="table_insert", table="People", rows=[{"Id": key} for key in ("1", "2", "3", "3")])
        steps = join("Sales", "People", ("CustomerId", "Id"))
        self.assertEqual(self.check(steps)[0]["left"], dict(rows=6, without_key=2, unmatched=2, repeated=1, repeated_keys=1))
        self.assertEqual([kind for kind, _ in self.said(steps)], ["right_repeats"])

    def test_a_saved_view_as_data(self):
        self.sheets()
        self.view("Lines", "SELECT CustomerId, Total FROM Sales")
        self.assertEqual([kind for kind, _ in self.said(join("Lines", "Customers", ("CustomerId", "Id")))], ["right_repeats", "types"])
        self.assertEqual([found["basis"] for found in self.answer(join_suggestions=dict(data=[dict(relation="Lines"), dict(relation="Sales")]))["suggestions"]], ["name", "name"])
        # Its first column can have any name, and it can be the second or the third table.
        self.view("Odd", """SELECT Item AS "a "" b.c", Total AS "select", CustomerId AS Id FROM Sales""")
        self.view("Deep", "SELECT * FROM Odd")
        steps = dict(join("Sales", "Odd", ("CustomerId", "Id")))
        steps["data"].append(dict(relation="Deep"))
        steps["joins"].append(dict(keys=[dict(left=dict(of="Odd", column="a \" b.c"), right=dict(of="Deep", column="a \" b.c"))]))
        self.assertEqual([found["known"] for found in self.check(steps)], [True, True])
        self.assertEqual([kind for kind, _ in self.said(join("Odd", "Customers", ("Id", "Id")))], ["right_repeats", "types"])

    def test_several_joins_and_keys(self):
        self.sheets()
        steps = dict(data=[dict(relation="Sales"), dict(relation="Customers"), dict(relation="Sales", alias="again")], joins=[
            *join("Sales", "Customers", ("CustomerId", "Id"), keep="all_left")["joins"],
            dict(keys=[dict(left=dict(of="again", column="CustomerId"), right=dict(of="Customers", column="Id")), dict(left=dict(of="Sales", column="Item"), right=dict(of="again", column="Item"))])])
        first, second = self.check(steps)
        self.assertEqual((first["left"]["rows"], second["left"]), (6, dict(rows=7, without_key=3, unmatched=3, repeated=0, repeated_keys=0)))
        self.assertEqual(second["warnings"], [])
        steps["joins"][1]["keys"].pop()
        self.assertIn("2 rows of the data before it match", self.check(steps)[1]["warnings"][0]["message"])

    def test_when_the_time_is_up_it_does_not_know(self):
        self.sheets()
        steps = join("Sales", "Customers", ("CustomerId", "Id"))
        with mock.patch.object(view_joins, "CHECK_SECONDS", -1):
            (found,) = self.check(steps)
        self.assertEqual((found["known"], found["left"], [warning["kind"] for warning in found["warnings"]]), (False, None, ["unknown"]))
        self.assertIn("does not know whether the join with Customers repeats rows", found["warnings"][0]["message"])

    def test_it_waits_for_formulas_and_arrays(self):
        self.edit([["Code", "Qty"], ["=1+1", "1"], ["", ""], ["5", "1"]])
        self.edit([["=SEQUENCE(2,1,2,0)"]], 2, 1)  # 2 in both rows, and the second one is in no cell
        self.edit([["Code"], ["2"]], 1, 5)
        self.source("Filled", "Sheet1!A1:B4")
        self.source("Codes", "Sheet1!E1:E2")
        for number in range(5):  # Each time right after an edit that changes every key and the size of the array
            self.edit([[f"=SEQUENCE({2 - number % 2},1,{number},0)"]], 2, 1)
            self.edit([[str(number)]], 2, 5)
            repeated = 1 - number % 2
            self.assertEqual(self.check(join("Codes", "Filled", "Code"))[0]["left"], dict(rows=1, without_key=0, unmatched=0, repeated=repeated, repeated_keys=repeated))

    def test_wrong_requests(self):
        self.sheets()
        steps = join("Sales", "Customers", ("CustomerId", "Id"))
        for code, request in (("INVALID_STEPS", dict(join_check=dict(data=[dict(relation="Sales")]))), ("INVALID_STEPS", dict(join_check=dict(steps, joins=[]))),
                              ("INVALID_STEPS", dict(join_suggestions=dict(data=[dict(relation="Sales")]))), ("INVALID_ARGUMENT", dict(join_suggestions=steps)),
                              ("INVALID_ARGUMENT", dict(join_check=steps, sql="SELECT 1")), ("INVALID_ARGUMENT", dict(preview=True)), ("INVALID_ARGUMENT", dict(preview=1, sql="SELECT 1")),
                              ("INVALID_ARGUMENT", dict(preview=True, sql="SELECT 1", values={}))):
            with self.subTest(request=request):
                self.fails(code, self.ask, **request)
        self.fails("STALE_STATE", self.jobs.start, dict(job_id="x", join_check=steps, expected_state="old"))
        job = self.finish(self.ask(join_check=steps))
        self.fails("QUERY_NOT_READY", self.jobs.page, job, dict(expected_state=self.book.state()))
        self.fails("INVALID_EXPORT_SCOPE", export_query, self.jobs, job, "csv", dict(expected_state=self.book.state()))


class SuggestionTests(WizardCase):
    def suggest(self, *names):
        return self.answer(join_suggestions=dict(data=[dict(relation=name) for name in names]))["suggestions"]

    def test_relationships_first_then_columns_that_share_a_name_and_values(self):
        for name, columns in (("Regions", [{"name": "Id", "type": "integer", "required": True, "unique": True}, {"name": "Name"}]),
                              ("Shops", [{"name": "Name"}, {"name": "Region", "type": "integer"}, {"name": "Id", "type": "integer"}])):
            mutate(self.book, action="table_create", name=name, columns=columns)
        mutate(self.book, action="table_insert", table="Regions", rows=[{"Id": 1, "Name": "West"}, {"Id": 2, "Name": "East"}])
        mutate(self.book, action="table_insert", table="Shops", rows=[{"Name": "a", "Region": 1, "Id": 2}, {"Name": "b", "Region": 1, "Id": 7}])
        mutate(self.book, action="relationship_create", name="ShopRegion", parent_table="Regions", parent_column="Id", child_table="Shops", child_column="Region")
        for order in (("Shops", "Regions"), ("Regions", "Shops")):
            (linked,) = self.suggest(*order)
            self.assertEqual({side["of"]: side["column"] for side in linked["keys"][0].values()}, dict(Regions="Id", Shops="Region"))
            self.assertEqual((linked["basis"], linked["reason"]), ("relationship", "The relationship ShopRegion connects Shops.Region with Regions.Id"))
        # Both have Name too, but no name is in both. Each Id numbers the rows of its own table.
        mutate(self.book, action="table_insert", table="Shops", rows=[{"Name": "West", "Region": 1, "Id": 9}])
        _, shared = self.suggest("Shops", "Regions")
        self.assertEqual((shared["basis"], shared["matched"], shared["sampled"], shared["reason"]), ("name", 1, 3, "Shops and Regions both have Name. 1 of the first 3 values in Shops are in Regions"))
        steps = dict(data=[dict(relation="Shops"), dict(relation="Regions")], joins=[dict(keys=linked["keys"])])
        self.assertEqual(self.check(view_steps.normalize(steps, self.catalog()))[0]["warnings"], [])

    def table(self, name, columns, *rows):
        mutate(self.book, action="table_create", name=name, columns=[{"name": column, "type": kind} for column, kind in columns.items()])
        for at in range(0, len(rows), 500):
            mutate(self.book, action="table_insert", table=name, rows=[dict(zip(columns, row)) for row in rows[at:at + 500]])

    def named(self, *names):
        """Return the suggestions that are no guess."""
        return [found for found in self.suggest(*names) if found["basis"] != "guess"]

    def test_the_numbers_that_two_tables_give_their_own_rows_connect_nothing(self):
        table = self.table
        table("Orders", dict(Id="integer", CustomerId="integer"), *((number, 1 + number % 3) for number in range(1, 31)))
        table("Customers", dict(Id="integer", Name="text"), *((number, f"n{number}") for number in range(1, 31)))
        self.assertEqual((self.named("Orders", "Customers"), self.named("Customers", "Orders")), ([], []))
        self.assertEqual(self.check(view_steps.normalize(join("Orders", "Customers", "Id"), self.catalog()))[0]["left"]["unmatched"], 0)  # Still possible by hand
        with mock.patch.object(view_joins, "SUGGEST_SECONDS", -1):
            self.assertEqual(self.suggest("Orders", "Customers"), [])
        # Repeated numbers, text, and a name that says what it counts still connect.
        table("Lines", dict(Id="integer", CustomerId="integer"), (1, 1), (1, 2), (2, 3))
        table("Codes", dict(Id="text"), ("a",), ("b",))
        table("Labels", dict(Id="text"), ("a",), ("c",))
        table("Details", dict(CustomerId="integer"), (1,), (2,))
        self.edit([["ID"], ["1"], ["2"], ["2.5"]])
        self.source("Halves", "Sheet1!A1:A4")
        for pair in (("Lines", "Customers"), ("Codes", "Labels"), ("Lines", "Details"), ("Halves", "Customers")):
            self.assertEqual(len(self.named(*pair)), 1, pair)

    def catalog(self):
        return saved_views.by_name(saved_views._snapshot(self.book, self.book.state())["catalog"])

    def test_the_best_match_comes_first_and_made_up_columns_never(self):
        self.edit([["Code", "Region", "Qty", "Note"], ["a", "x", "1", "1"], ["b", "x", "2", "2"], ["c", "y", "3", "3"]])
        self.edit([["Note", "Qty", "region", "CODE"], ["'1", "1", "x", "c"], ["'2", "9", "z", "b"], ["'3", "#N/A", "", "a"]], 1, 11)
        self.source("One", "Sheet1!A1:D4")
        self.source("Two", "Sheet1!K1:N4")
        self.assertEqual([(found["keys"][0]["left"]["column"], found["keys"][0]["right"]["column"], found["matched"]) for found in self.suggest("One", "Two")],
                         [("Code", "CODE", 3), ("Region", "region", 2), ("Qty", "Qty", 1)])
        self.assertEqual(self.suggest("One", "One"), [])
        found = self.answer(join_suggestions=dict(data=[dict(relation="One", alias="a"), dict(relation="One", alias="b"), dict(relation="Two", alias="c")]))["suggestions"]
        self.assertEqual({entry["keys"][0]["left"]["of"] for entry in found}, {"a", "b"})
        with mock.patch.object(view_joins, "SUGGEST_SECONDS", -1):
            late = self.suggest("One", "Two")
        self.assertEqual({(found["matched"], found["sampled"]) for found in late}, {(None, None)})
        self.assertIn("There was no time to compare the values", late[0]["reason"])

    def guesses(self, *names):
        """Return the guesses as pairs of columns, those of the earlier data on the left."""
        return [tuple(f"{side['of']}.{side['column']}" for side in found["keys"][0].values()) for found in self.suggest(*names) if found["basis"] == "guess"]

    def test_a_key_with_another_name_is_a_guess_in_both_directions(self):
        self.table("Orders", dict(Id="integer", CustomerId="integer", Total="integer"), *((number, 1 + number % 3, 5) for number in range(1, 31)), (31, 99, 5), (32, None, 5))
        self.table("Customers", dict(Id="integer", Name="text"), *((number, f"n{number}") for number in range(1, 31)))
        reason = "CustomerId in Orders seems to name a row of Customers, where all values of Id are different. 30 of the first 31 values of CustomerId are in Id"
        order, customer = dict(of="Orders", column="CustomerId"), dict(of="Customers", column="Id")
        for names, keys in ((("Orders", "Customers"), dict(left=order, right=customer)), (("Customers", "Orders"), dict(left=customer, right=order))):
            self.assertEqual(self.suggest(*names), [dict(keys=[keys], basis="guess", matched=30, sampled=31, reason=reason)])
        # A relationship between the same columns says more.
        mutate(self.book, action="table_create", name="Shops", columns=[{"name": "Id", "type": "integer", "required": True, "unique": True}])
        mutate(self.book, action="table_insert", table="Shops", rows=[{"Id": 1}, {"Id": 2}])
        self.table("Sales", dict(ShopId="integer"), (1,), (2,))
        self.assertEqual(self.guesses("Sales", "Shops"), [("Sales.ShopId", "Shops.Id")])
        mutate(self.book, action="relationship_create", name="SaleShop", parent_table="Shops", parent_column="Id", child_table="Sales", child_column="ShopId")
        for names in (("Sales", "Shops"), ("Shops", "Sales")):
            self.assertEqual([found["basis"] for found in self.suggest(*names)], ["relationship"])

    def test_the_names_that_a_guess_needs(self):
        """Every value matches here, so only the names decide, and whether a name without a word for a key has text."""
        def customers(expected, *references):
            return [("Customers", "Id", reference, expected) for reference in references]
        numbers = [*customers(True, "CustomerId", "customer_id", "CUSTOMER ID", "customerid", "CustomerNo", "Customer No.", "Customer #", "CustomersId", "customer_key", "CustomerCode", "customer_code", "Customer CODE", "customerCode"),
                   *(("Customers", key, "CustomerId", True) for key in ("No", "KEY", "_id", "Row ID", "Customer_No", "customer number", "Code", "Customer Code")),
                   ("Customer", "Id", "CustomerId", True), ("Categories", "Id", "CategoryId", True), ("Category", "Id", "Category_Id", True), ("Boxes", "Id", "BoxId", True), ("Buses", "Id", "BusNo", True),
                   ("Status", "Id", "StatusId", True), ("Order_Lines", "Id", "Order Line ID", True), ("Addresses", "Id", "AddressId", True), ("Address", "Id", "Address No", True), ("Movies", "Id", "MovieId", True),
                   *customers(False, "SupplierId", "PaidId", "Paid", "Grid", "Total", "CustomerName", "OldCustomerId", "Id2", "Custom", "Customer Idea"),
                   *(("Customers", key, "CustomerId", False) for key in ("Total", "Paid", "SupplierId", "CustomerCount", "Customer")),
                   ("Plans", "Id", "PlaneId", False), ("Planes", "Id", "PlanId", False), ("Bars", "Id", "Barcode", False), ("Bars", "Barcode", "BarId", False), ("Posts", "Id", "POSTCODE", False),
                   # An amount, a place in an order, TRUE, or how many there are
                   ("Prices", "Id", "Price", False), ("Orders", "Id", "Order", False), *customers(False, "Customer", "Customers", "Customers #", "Customers No", "customers_number", "CustomersNum"), ("Customer", "Id", "Customers No", False), ("Menus", "Id", "Menus #", False), ("Status", "Id", "StatusNo", False)]
        text = [*customers(True, "Customer", "Customers", "customer", "CustomerId"), ("Status", "Id", "Status", True), ("Countries", "Code", "Country", True), ("Grids", "Id", "Grid", True), ("Box", "Id", "Box", True), ("Barcodes", "Code", "Barcode", True),
                *customers(False, "Supplier", "Custom", "Customer Name")]
        for table, key, reference, expected, values in [(*case, values) for cases, values in ((numbers, ["1", "2", "3"]), (text, ["a", "b", "c"])) for case in cases]:
            with self.subTest(table=table, key=key, reference=reference, values=values):
                self.edit([[key, "", reference], *([one, "", one] for one in values)], 1, 1)
                self.source(table, "Sheet1!A1:A4")
                self.source("Bills", "Sheet1!C1:C4")
                try:
                    self.assertEqual((self.guesses("Bills", table), self.guesses(table, "Bills")), (
                        [(f"Bills.{reference}", f"{table}.{key}")], [(f"{table}.{key}", f"Bills.{reference}")]) if expected else ([], []))
                finally:
                    for name in (table, "Bills"):
                        mutate(self.book, action="source_delete", source=name)
        # One number is enough to doubt a name without a word for a key. Both ways to write an accent are the same.
        self.edit([["Id", "", "Customer", "Cafe\u0301Id"], ["a", "", "a", "1"], ["b", "", "b", "2"], ["1", "", "1", ""]])
        self.source("Customers", "Sheet1!A1:A4")
        self.source("Slips", "Sheet1!C1:D4")
        self.assertEqual(self.guesses("Slips", "Customers"), [])
        self.assertTrue(view_joins._refers("Cafe\u0301Id", "Caf\u00e9s"))

    def test_the_values_that_a_guess_needs(self):
        def compare(keys, references):
            rows = max(len(keys), len(references))
            filled = [[*pair] for pair in zip(keys + [""] * (rows - len(keys)), references + [""] * (rows - len(references)))]
            self.edit([["Id", "CustomerId"], *filled, *([["", ""]] * (12 - rows))])
            return [(found["matched"], found["sampled"]) for found in self.suggest("Orders", "Customers")]
        self.edit([["Id", "CustomerId"]])
        self.source("Customers", "Sheet1!A1:A13")
        self.source("Orders", "Sheet1!B1:B13")
        self.assertEqual(compare(["1", "2", "3"], ["1", "1", "3", "2"]), [(4, 4)])
        self.assertEqual(compare(["1", "2", "3"], ["1", "2", "8", "9"]), [(2, 4)])  # Half is enough.
        self.assertEqual(compare(["1", "2", "3"], ["1", "1", "2", "2", "5", "6", "7", "8", "9"]), [])
        self.assertEqual(compare(["1", "2", "2"], ["1", "2"]), [])  # A key names one row.
        self.assertEqual(compare(["1", "", "", "2"], ["", "#N/A", "2"]), [(1, 1)])  # Empty cells and errors are no values.
        self.assertEqual(compare(["1", "2"], ["'1", "'2"]), [])  # Text never matches numbers in a sheet.
        self.assertEqual(compare(["a", "b"], ["b", "b"]), [(2, 2)])
        self.assertEqual((compare(["1"], []), compare([], ["1"]), compare([], [])), ([], [], []))
        with mock.patch.object(view_joins, "SAMPLE", 2):
            self.edit([["Total"], *[["5"]] * 12], 1, 3)
            self.source("Bills", "Sheet1!B1:C13")
            self.assertEqual(compare(["1", "2"], ["", "", "", "2", "1", "8", "8", "8"]), [(2, 2)])
            self.table("Members", dict(MemberNo="integer"), (6,), (7,), (1,), (2,))
            self.table("Dues", dict(MemberNo="integer"), (1,), (2,))
            self.assertEqual(self.suggest("Members", "Dues"), [])  # A key with the same name has another rule, and is no guess.
            self.assertEqual([(found["matched"], found["sampled"]) for found in self.suggest("Bills", "Customers")], [(2, 2)])  # The first values, not the first rows

    def test_guesses_beside_other_suggestions(self):
        self.edit([["Id", "No", "Name"], ["1", "1", "a"], ["2", "2", "b"], ["3", "9", "c"]])
        self.edit([["Id", "CustomerNo", "Name", "ShopId"], ["1", "1", "b", "1"], ["2", "9", "a", "1"]], 1, 5)
        self.edit([["Id", "CustomerId"], ["1", "3"], ["2", "2"]], 1, 10)
        for name, area in (("Customers", "A1:C4"), ("Orders", "E1:H3"), ("Shops", "J1:K3")):
            self.source(name, f"Sheet1!{area}")
        # Names first. A reference has one guess for a table: the better match, and of two equal ones the key that is called like it.
        def suggested(*names):
            return [(found["basis"], found["keys"][0]["left"]["column"], found["keys"][0]["right"]["column"], found["matched"]) for found in self.suggest(*names)]
        self.assertEqual(suggested("Orders", "Customers"), [("name", "Name", "Name", 2), ("guess", "CustomerNo", "No", 2)])
        self.edit([["2"]], 3, 6)
        self.edit([["Number"]], 1, 2)
        self.assertEqual(self.guesses("Orders", "Customers"), [("Orders.CustomerNo", "Customers.Number")])
        self.edit([["3"]], 3, 6)
        self.assertEqual(self.guesses("Orders", "Customers"), [("Orders.CustomerNo", "Customers.Id")])
        # The new table connects with each one before it, also in the other direction. The shop of an order is the reference there.
        self.assertEqual(self.guesses("Customers", "Orders", "Shops"), [("Customers.Id", "Shops.CustomerId"), ("Orders.ShopId", "Shops.Id")])
        # A column with the same name on the other side says more, so nothing is guessed for it.
        self.edit([["CustomerNo"], ["1"], ["3"], ["8"]], 1, 2)
        self.assertEqual(suggested("Orders", "Customers"), [("name", "CustomerNo", "CustomerNo", 2), ("name", "Name", "Name", 2)])
        # Unless it has none of the values
        self.edit([["7"], ["8"], ["9"]], 2, 2)
        self.assertEqual(suggested("Orders", "Customers"), [("name", "Name", "Name", 2), ("guess", "CustomerNo", "Id", 2)])
        # The same table twice connects with other tables, not with itself.
        found = self.answer(join_suggestions=dict(data=[dict(relation="Orders", alias="a"), dict(relation="Orders", alias="b"), dict(relation="Customers", alias="c")]))["suggestions"]
        self.assertEqual([entry["keys"][0]["left"]["of"] for entry in found if entry["basis"] == "guess"], ["a", "b"])
        found = self.answer(join_suggestions=dict(data=[dict(relation="Customers", alias="a"), dict(relation="Customers", alias="b"), dict(relation="Orders", alias="c")]))["suggestions"]
        self.assertEqual([entry["keys"][0]["left"]["of"] for entry in found if entry["basis"] == "guess"], ["a", "b"])
        self.edit([["Id", "TreeId"], ["1", "1"], ["2", "1"]], 1, 14)
        self.source("Trees", "Sheet1!N1:O3")
        self.assertEqual(self.suggest("Trees", "Trees"), [])
        # The column _row of each source is no reference to a table of this name.
        self.source("Rows", "Sheet1!N1:N3")
        self.assertEqual((self.guesses("Orders", "Rows"), self.guesses("Rows", "Orders")), ([], []))
        # A wide table does not make endless work.
        names = [f"Customer{' ' * number}Id" for number in range(30)]
        self.edit([names, ["1"] * 30, ["2"] * 30], 20, 1)
        self.source("Wide", "Sheet1!A20:AD22")
        self.assertEqual(len(self.guesses("Wide", "Customers")), view_joins.MAX_CANDIDATES)

    def test_every_earlier_table_gets_its_share_of_the_limit(self):
        self.edit([["Id", "No", "Code", "Key", *"abcdefghijklm"], *([str(number)] * 17 for number in range(1, 4))])
        self.source("Items", "Sheet1!A1:Q4")
        for number in range(4):
            self.edit([["ItemId", "Item No", *"abcdefghijklm"], ["1"] * 15, ["2"] * 15], 6 + 4 * number, 1)
            self.source(f"T{number}", f"Sheet1!A{6 + 4 * number}:O{8 + 4 * number}")
        found = self.suggest("T0", "T1", "T2", "T3", "Items")
        self.assertEqual([entry["keys"][0]["left"]["of"] for entry in found if entry["basis"] == "name"], [f"T{number}" for number in range(4) for _ in range(3)])
        self.assertEqual([entry["keys"][0]["left"]["of"] for entry in found if entry["basis"] == "guess"], ["T0", "T0", "T1", "T1", "T2", "T2", "T3", "T3"])

    def test_a_reference_that_a_relationship_explains_is_not_guessed_again(self):
        mutate(self.book, action="table_create", name="Customers", columns=[{"name": name, "type": "integer", "required": True, "unique": True} for name in ("Id", "No")])
        mutate(self.book, action="table_insert", table="Customers", rows=[{"Id": number, "No": 4 - number} for number in range(1, 4)])
        self.table("Orders", dict(CustomerNo="integer", CustomerId="integer"), (1, 1), (2, 2))
        mutate(self.book, action="relationship_create", name="Buyer", parent_table="Customers", parent_column="No", child_table="Orders", child_column="CustomerNo")
        for names in (("Orders", "Customers"), ("Customers", "Orders")):
            self.assertEqual([(found["basis"], {side["of"]: side["column"] for side in found["keys"][0].values()}) for found in self.suggest(*names)],
                             [("relationship", dict(Orders="CustomerNo", Customers="No")), ("guess", dict(Orders="CustomerId", Customers="Id"))])

    def test_a_large_key_is_read_to_its_end(self):
        self.table("Customers", dict(Id="integer"), *((number,) for number in range(1, 1501)))
        self.table("Orders", dict(CustomerId="integer"), *((number,) for number in range(1201, 1301)))
        self.assertEqual([found["matched"] for found in self.suggest("Orders", "Customers")], [100])
        mutate(self.book, action="table_insert", table="Customers", rows=[{"Id": 1500}])  # No order has it.
        self.assertEqual(self.suggest("Orders", "Customers"), [])

    def test_the_values_are_compared_as_in_the_join(self):
        """What a guess says about the key and the numbers is what the check of the join finds."""
        def agree(*names):
            found = self.suggest(*names)
            for guess in found:
                checked = self.check(dict(data=[dict(relation=name) for name in names], joins=[dict(keys=guess["keys"])]))[0]
                child = checked["left" if guess["keys"][0]["left"]["column"].startswith("Customer") else "right"]
                self.assertEqual((guess["matched"], guess["sampled"], child["repeated"]), (child["rows"] - child["unmatched"], child["rows"] - child["without_key"], 0))
            return [guess["matched"] for guess in found]
        self.table("Orders", dict(CustomerId="integer"), (1,), (2,))
        self.table("Bills", dict(CustomerId="text"), ("1",), ("2",))
        for second, orders, bills in (("'01", [], [2]), ("'1", [], []), ("1.0", [], []), ("3", [2], [2])):
            self.edit([["Id"], ["1"], [second], ["2"]])
            self.source("Customers", "Sheet1!A1:A4")
            with self.subTest(second=second):
                self.assertEqual((agree("Orders", "Customers"), agree("Customers", "Orders"), agree("Bills", "Customers"), agree("Customers", "Bills")), (orders, orders, bills, bills))
            mutate(self.book, action="source_delete", source="Customers")
        # The left side of a join decides whether small and capital letters are the same.
        self.table("Codes", dict(Code="text"), ("ab",), ("cd",))
        self.table("Sales", dict(CustomerCode="text"), ("AB",), ("cd",), ("CD",), ("Ab",), ("aB",))
        self.view("Customers", "SELECT Code COLLATE NOCASE AS Code FROM Codes")
        self.assertEqual((agree("Customers", "Sales"), agree("Sales", "Customers")), ([5], []))
        self.view("Loose", "SELECT CustomerCode COLLATE NOCASE AS CustomerCode FROM Sales")
        self.assertEqual(agree("Loose", "Customers"), [5])
        mutate(self.book, action="table_insert", table="Codes", rows=[{"Code": "AB"}])
        mutate(self.book, action="view_save", view="Customers", sql="SELECT Code FROM Codes")
        self.assertEqual(agree("Loose", "Customers"), [])

    def test_a_column_that_cannot_be_read_does_not_hide_the_others(self):
        self.table("Bills", dict(Id="integer", City="text", Region="text", CustomerId="integer", CustomerKey="integer"), (1, "x", "y", 1, 1), (1, "z", "y", 2, 2))
        self.view("Customers", "SELECT Id, City, Id AS Key, CustomerId, json_extract('{' || Id, '$') AS Region, json_extract('{' || Id, '$') AS No FROM (SELECT Id + CustomerId - 1 AS Id, City, 9 AS CustomerId FROM Bills)")
        self.assertEqual([(found["basis"], found["keys"][0]["left"]["column"], found["keys"][0]["right"]["column"]) for found in self.suggest("Bills", "Customers")],
                         [("name", "Id", "Id"), ("name", "City", "City"), ("guess", "CustomerId", "Id"), ("guess", "CustomerKey", "Key")])

    def test_when_the_time_is_up_the_answer_says_so(self):
        for name, columns in (("Orders", dict(CustomerId="integer", City="text")), ("Customers", dict(Id="integer", City="text")), ("Bills", dict(CustomerId="integer")), ("Towns", dict(Size="integer", City="text"))):
            self.table(name, columns, *((number, "x")[:len(columns)] for number in (1, 2)))
        def answer(*names, asked=99, code="TIMEOUT"):
            """Answer with time for so many questions."""
            plan, _ = view_joins.plan(self.book, "join_suggestions", dict(expected_state=self.book.state(), join_suggestions=dict(data=[dict(relation=name) for name in names])))
            left = iter(range(asked))
            def ask(sql):
                if next(left, None) is None:
                    raise EngineError(code, "", 409)
                return self.book.db.execute(sql).fetchall()
            found = view_joins.run(plan, ask)
            return [(entry["basis"], entry["keys"][0]["left"]["of"], entry["matched"]) for entry in found["suggestions"]], found["timed_out"]
        name, late, order, bill = ("name", "Orders", 2), ("name", "Orders", None), ("guess", "Orders", 2), ("guess", "Bills", 2)
        self.assertEqual(answer("Orders", "Bills", "Customers"), ([name, order, bill], False))
        self.assertEqual(answer("Orders", "Bills", "Customers", asked=2), ([name, order], True))
        self.assertEqual(answer("Orders", "Bills", "Customers", asked=1), ([name], True))
        self.assertEqual(answer("Orders", "Bills", "Customers", asked=0), ([late], True))
        self.assertEqual(answer("Orders", "Towns", asked=0), ([late], True))  # Nothing to guess there
        self.assertEqual((answer("Bills", "Customers", asked=0), answer("Bills", "Bills", asked=0)), (([], True), ([], False)))
        for code in ("CANCELLED", "STALE_STATE", "SQL_DENIED"):
            for asked in (0, 1):
                self.fails(code, lambda: answer("Orders", "Customers", asked=asked, code=code))
        with mock.patch.object(view_joins, "SUGGEST_SECONDS", -1):
            self.assertEqual(self.answer(join_suggestions=dict(data=[dict(relation="Bills"), dict(relation="Customers")])), dict(suggestions=[], timed_out=True))


class PreviewTests(WizardCase):
    def rows_of(self, job):
        return [tuple(row["values"]) for row in self.jobs.page(job, dict(expected_state=self.book.state()))["rows"]]

    def test_the_first_hundred_rows_in_the_order_of_the_sql(self):
        self.edit([["Code"], *([str(n)] for n in range(150, 0, -1)), ["#N/A"]])
        self.source(reference="Sheet1!A1:A152")
        job = self.finish(self.ask(preview=True, sql="SELECT Code FROM Sales WHERE Code > 20 ORDER BY Code"))
        result = self.jobs.access(job)["result"]
        self.assertEqual((result["row_count"], result["more"], result["source_errors"][0]["count"]), (100, True, 1))
        self.assertEqual(self.rows_of(job), [(n,) for n in range(21, 121)])
        for count in (100, 99):
            result = self.answer(preview=True, sql=f"SELECT Code FROM Sales LIMIT {count}")
            self.assertEqual((result["row_count"], result["more"]), (count, False))
        job = self.finish(self.ask(preview=True, sql="SELECT 1 AS a"))
        self.fails("INVALID_EXPORT_SCOPE", export_query, self.jobs, job, "csv", dict(expected_state=self.book.state()))
        self.fails("SQL_DENIED", self.answer, preview=True, sql="SELECT source FROM cells")
        job = self.finish(self.ask(preview=True, sql="SELECT 1 AS a"))
        self.edit([["1"]], 9, 9)
        self.assertEqual(self.jobs.access(job)["status"], "stale")
        self.assertNotIn("result", self.jobs.access(job))

    def test_a_new_request_ends_the_earlier_one_and_leaves_other_results_alone(self):
        self.sheets()
        self.jobs.start(dict(job_id="sql", sql="SELECT 1 AS a", expected_state=self.book.state()))
        self.finish("sql")
        entered, go, real = threading.Event(), threading.Event(), query_jobs.QueryJobs._results

        def slow(jobs, entry, *arguments):
            if entry["sql"].endswith("slow"):
                entered.set()
                go.wait(20)
            yield from real(jobs, entry, *arguments)
        self.addCleanup(go.set)
        with mock.patch.object(query_jobs.QueryJobs, "_results", slow):
            first = self.ask(preview=True, sql="SELECT Item FROM Sales -- slow")
            self.assertTrue(entered.wait(20))
            check = self.ask(join_check=join("Sales", "Customers", ("CustomerId", "Id")))
            second = self.ask(preview=True, sql="SELECT Item FROM Sales")
            self.assertEqual(self.rows_of(self.finish(second))[0], ("a",))
            go.set()
            self.fails("CANCELLED", self.finish, first)
        self.assertEqual(self.jobs.access(self.finish(check))["status"], "completed")
        third = self.finish(self.ask(preview=True, sql="SELECT Item FROM Sales"))
        self.assertEqual((self.jobs.access(second)["status"], self.jobs.access(third)["status"], self.jobs.access("sql")["status"]), ("cancelled", "completed", "completed"))
        self.jobs.access(third, "cancel")
        self.assertEqual(self.jobs.access(third)["status"], "cancelled")

    def test_requests_share_a_copy_while_it_has_what_the_workbook_shows(self):
        self.edit([["Code", "Qty"], ["a", "=NOW()"]])
        self.edit([["Code"], ["a"]], 1, 5)
        self.source(reference="Sheet1!A1:B2")
        self.source("Other", "Sheet1!E1:E2")
        self.idle()
        with mock.patch.object(self.jobs, "_snapshot", wraps=self.jobs._snapshot) as copied:
            def rows(sql):
                before = copied.call_count
                return self.rows_of(self.finish(self.ask(preview=True, sql=sql))), copied.call_count - before
            first, count = rows("SELECT Qty FROM Sales")
            self.assertEqual(count, 1)
            path = self.jobs.copy["path"]
            self.assertEqual(rows("SELECT Qty, Code FROM Sales")[1], 0)
            self.assertEqual(rows("SELECT Code FROM Other")[1], 1)  # Its results may be missing in the first copy.
            self.assertFalse(path.exists())
            rows("SELECT * FROM Sales JOIN Other USING (Code)")
            self.assertEqual(rows("SELECT Code FROM Other")[1], 0)
            self.book.recalculate()
            self.idle()
            again, count = rows("SELECT Qty FROM Sales")
            self.assertEqual(count, 1)
            self.assertNotEqual(again, first)
            self.edit([["b"]], 2, 1)
            self.assertEqual(rows("SELECT Code FROM Sales"), ([("b",)], 1))
            self.view("V", "SELECT 1 AS a FROM Sales")
            self.assertEqual(rows("SELECT a FROM V"), ([(1,)], 1))
            mutate(self.book, action="view_save", view="V", sql="SELECT 2 AS a FROM Sales")
            self.assertEqual(rows("SELECT a FROM V"), ([(2,)], 1))
        self.jobs.copy_seconds = .1
        path = self.jobs.copy["path"]
        self.finish(self.ask(preview=True, sql="SELECT Code FROM Sales"))
        self.jobs._forget(self.jobs.copy)
        deadline = time.monotonic() + 20
        while path.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertFalse(path.exists())
        self.finish(self.ask(preview=True, sql="SELECT Code FROM Sales"))
        path = self.jobs.copy["path"]
        self.jobs.close()
        self.assertFalse(path.exists())

    def test_an_edit_during_a_request_never_gives_rows_of_the_earlier_data(self):
        self.sheets()
        real = self.jobs._share

        def edited(entry):
            found = real(entry)
            self.edit([["9"]], 2, 1)
            return found
        with mock.patch.object(self.jobs, "_share", edited), self.assertRaises(EngineError) as caught:
            self.finish(self.ask(preview=True, sql="SELECT CustomerId FROM Sales"))
        self.assertEqual(caught.exception.body["code"], "STALE_STATE")


if __name__ == "__main__":
    unittest.main()
