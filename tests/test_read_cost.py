# SPDX-License-Identifier: GPL-3.0-only
"""A read encodes its cells once, and refuses the same reads with the same errors as when it encoded each by itself."""
from pathlib import Path
import tempfile
from types import MappingProxyType
import unittest
from unittest.mock import patch
import uuid
from datahorizon import engine
from datahorizon.engine import EngineError,Workbook,encoded

LIMIT=4*1024*1024
MODES=(("fresh",{},{}),("cached",{"calculation":"cached"},{}),("current",{},{"require_current":True}))
TOO_LARGE=("READ_LIMIT","Read response exceeds 4 MiB; request a smaller range")


def failure(call):
    try:call()
    except EngineError as error:return error.body["code"]
    except (ValueError,TypeError) as error:return type(error).__name__
    return None


class ReadCostTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.book=Workbook(Path(temp.name)/"read.dhwb",create=True);self.addCleanup(self.book.close)
        self.sheet=self.book.sheet("Sheet1")

    def store(self,*cells):
        """Write stored cells as they are: (row, col, source, kind[, style])."""
        self.book.db.execute("BEGIN")
        self.book.db.executemany("INSERT OR REPLACE INTO cells(sheet_id,row,col,source,kind,style) VALUES(?,?,?,?,?,?)",
                                 [(self.sheet,*cell,*(["{}"] if len(cell)==4 else [])) for cell in cells])
        self.book.db.execute("COMMIT")

    def read(self,mode="fresh",rows=1,cols=1,**args):
        _,extra,options=next(item for item in MODES if item[0]==mode)
        return self.book.read("Sheet1",{"r2":rows,"c2":cols,**extra,**args},limit=engine.MAX_CELLS,**options)

    def refusal(self,*args,**kwargs):
        with self.assertRaises(EngineError) as caught:self.read(*args,**kwargs)
        return caught.exception.body["code"],caught.exception.body["message"]

    def cells_read(self,*args,**kwargs):
        """How many stored cells a refused read takes from the file, and its error."""
        taken=0
        stored=self.book.range_cells
        def counting(*scope):
            nonlocal taken
            for cell in stored(*scope):
                taken+=1
                yield cell
        with patch.object(self.book,"range_cells",counting):error=self.refusal(*args,**kwargs)
        return taken,error

    def test_damaged_styles_are_refused(self):
        def exported():
            with self.book.stream_workbook() as stream:
                for _,cells in stream:list(cells)
        for text,read,raw in (("[]","INVALID_STYLE",None),("null","INVALID_STYLE",None),('"x"',"INVALID_STYLE",None),
                              ("{","JSONDecodeError","INVALID_INPUT"),(" {}",None,None),('{"nope":1}',"UNSUPPORTED_STYLE",None)):
            self.store((1,1,"1","auto",text))
            with self.subTest(style=text):
                for mode,_,_ in MODES:self.assertEqual(failure(lambda:self.read(mode)),read,mode)
                self.assertEqual(failure(exported),read)
                self.assertEqual(failure(lambda:self.book.raw(self.sheet,1,1)),raw)
                self.assertFalse(self.book.db.in_transaction)

    def test_only_an_empty_dict_skips_the_style_check(self):
        item={"source":"1","kind":"auto"}
        for style in ([],(),"",None,MappingProxyType({})):
            with self.subTest(style=style):self.assertEqual(failure(lambda:engine.typed({**item,"style":style})),"INVALID_STYLE")
        self.assertEqual(engine.typed({**item,"style":{}})["style"],{})

    def test_escaped_text_counts_in_full(self):
        # 1.35 to 1.9 MB as UTF-8, but every character becomes \uXXXX in the source, the value and the display.
        for character,length in (("\x01",30000),("\u00e9",30000),("\u6f22",20000),("\U0001f600",15000)):
            self.store(*((row,1,character*length,"text") for row in range(1,33)))
            for mode,_,_ in MODES:
                with self.subTest(character=ascii(character),mode=mode):self.assertEqual(self.refusal(mode,rows=32),TOO_LARGE)

    def test_read_just_below_limit_succeeds(self):
        # A null cell shows its source once, so its length moves the size of the response byte by byte.
        for character,length in (("a",30000),("\x01",30000),("\u00e9",30000),("\u6f22",20000),("\U0001f600",15000)):
            width=len(encoded(character))-2
            count=(LIMIT-100_000)//(3*width*length+200)
            self.book.db.execute("DELETE FROM cells")
            self.store(*((row,1,character*length,"text") for row in range(1,count+1)))
            for mode,_,_ in MODES:
                with self.subTest(character=ascii(character),mode=mode):
                    self.store(*((count+1,col,"","null") for col in range(1,17)))
                    missing=LIMIT-len(encoded(self.read(mode,count+1,16)))
                    self.assertGreater(missing,0)
                    for off,error in ((-1,None),(0,None),(1,TOO_LARGE)):
                        lengths=[min(65000,max(0,missing+off-65000*index)) for index in range(16)]
                        self.assertEqual(sum(lengths),missing+off)
                        self.store(*((count+1,col,"x"*size,"null") for col,size in enumerate(lengths,1)))
                        if error:self.assertEqual(self.refusal(mode,count+1,16),error)
                        else:self.assertEqual(len(encoded(self.read(mode,count+1,16))),LIMIT+off)

    def test_cells_added_after_the_stored_ones_count_exactly(self):
        # Spilled cells and a comment on an empty cell join the stored cells, whose last block is only partly full.
        count=40
        spill=(count+2,1,"=SEQUENCE(1,2)","formula")
        blank=(count+2,2,"","auto",'{"bold":true}')  # the spilled value replaces this stored cell
        for name,stored,comment in (("spill",[spill],False),("spill over a cell",[spill,blank],False),
                                    ("comment",[],True),("all",[spill,blank],True)):
            self.book.db.execute("DELETE FROM cells")
            self.store(*((row,1,"a"*30000,"text") for row in range(1,count+1)),*stored)
            if comment:
                self.book.mutate({"action":"comment_add","text":"note","row":count+3,"col":1,
                                  "operation_id":uuid.uuid4().hex,"expected_state":self.book.state()})
            for mode in ("fresh","current"):
                with self.subTest(added=name,mode=mode):
                    self.store(*((count+1,col,"","null") for col in range(1,17)))
                    found=self.read(mode,count+3,16)
                    kinds=[cell["kind"] for cell in found["cells"] if cell["row"]>count+1]
                    self.assertEqual(kinds,(["formula","spilled"] if stored else [])+(["blank"] if comment else []))
                    missing=LIMIT-len(encoded(found))
                    for off,error in ((-1,None),(0,None),(1,TOO_LARGE)):
                        lengths=[min(65000,max(0,missing+off-65000*index)) for index in range(16)]
                        self.assertEqual(sum(lengths),missing+off)
                        self.store(*((count+1,col,"x"*size,"null") for col,size in enumerate(lengths,1)))
                        if error:self.assertEqual(self.refusal(mode,count+3,16),error)
                        else:self.assertEqual(len(encoded(self.read(mode,count+3,16))),LIMIT+off)
            if comment:self.book.db.execute("DELETE FROM dh_cell_attachments")

    def test_the_first_error_is_reported(self):
        # Rows 1-32 are too much for one read; a damaged cell counts only when it comes before the limit is passed.
        text=[(row,1,"\x01"*30000,"text") for row in range(1,33)]
        for mode,_,_ in MODES:
            for row,error in ((2,"INVALID_STYLE"),(7,"INVALID_STYLE"),(8,"INVALID_STYLE"),(9,"READ_LIMIT"),(10,"READ_LIMIT")):
                with self.subTest(mode=mode,row=row):
                    self.store(*text,(row,1,"1","auto","[]"))
                    self.assertEqual(self.refusal(mode,rows=32)[0],error)
        # The same with cells so small that many are counted together.
        small=[(row,col,"\x01"*150,"text") for row in range(1,101) for col in range(1,21)]
        last=next(count for count in range(1,2000) if self.size_with(small,count+1)>LIMIT)
        for mode,_,_ in MODES:
            for index,error in ((last,"INVALID_STYLE"),(last+1,"READ_LIMIT")):
                with self.subTest(mode=mode,index=index):
                    row,col=small[index][:2]
                    self.store(*small,(row,col,"1","auto","[]"))
                    self.assertEqual(self.refusal(mode,100,20)[0],error)

    def size_with(self,cells,count):
        """The size of a response with the first cells of a list, from the size of a response with a few of them."""
        if not hasattr(self,"sizes"):
            self.book.db.execute("DELETE FROM cells");self.store(*cells[:40])
            found=self.read(rows=100,cols=20)
            self.sizes=[len(encoded({**found,"cells":[]}))]
            # Only the digits of the row and column differ between the cells.
            shape=len(encoded(found["cells"][0]))-2
            for index,(row,col,*_) in enumerate(cells):
                self.sizes.append(self.sizes[-1]+shape+len(str(row))+len(str(col))+bool(index))
        return self.sizes[count]

    def test_large_cells_stop_a_read_early(self):
        # Without a check on the way a read would build all of them before it is refused.
        self.store(*((row,1,"\U0001f600"*16000,"text") for row in range(1,201)))
        for mode,_,_ in MODES:
            taken,error=self.cells_read(mode,rows=200)
            with self.subTest(mode=mode):self.assertEqual(error,TOO_LARGE);self.assertLessEqual(taken,9)

    def test_hidden_results_stop_a_read_early(self):
        # The source is short and the display empty; only the value is long.
        style=encoded({"format":"custom","number_format":";;;"})
        self.store(*((row,1,'=REPT("\U0001f600",15000)',"formula",style) for row in range(1,101)))
        self.assertEqual(self.read()["cells"][0]["display"],"")
        for mode in ("fresh","current"):
            taken,error=self.cells_read(mode,rows=100)
            with self.subTest(mode=mode):self.assertEqual(error,TOO_LARGE);self.assertLessEqual(taken,32)

    def test_long_error_messages_stop_a_read_early(self):
        # Neither the source, the value nor the display shows that the message repeats the text of another cell.
        self.store((1,1,"\x01"*60000,"text"),*((row,2,"=VALUE($A$1)","formula") for row in range(1,101)))
        self.assertGreater(len(self.read(cols=2)["cells"][1]["error"]),60000)
        for mode in ("fresh","current"):
            taken,error=self.cells_read(mode,rows=100,cols=2)
            with self.subTest(mode=mode):self.assertEqual(error,TOO_LARGE);self.assertLessEqual(taken,16)

    def test_cells_do_not_share_a_style(self):
        self.store(*((row,1,str(row),"auto",style) for row,style in enumerate(("{}","{}",'{"bold":true}','{"bold":true}'),1)))
        for mode,_,_ in MODES:
            with self.subTest(mode=mode):
                cells=self.read(mode,rows=4)["cells"];cells[0]["style"]["italic"]=cells[2]["style"]["italic"]=True
                self.assertEqual([cell["style"] for cell in cells[1::2]],[{},{"bold":True}])
                self.assertEqual([cell["style"] for cell in self.read(mode,rows=4)["cells"]],[{},{},{"bold":True},{"bold":True}])
        self.book.raw(self.sheet,1,1)["style"]["italic"]=True
        self.assertEqual(self.book.raw(self.sheet,1,1)["style"],{});self.assertEqual(self.book.raw(self.sheet,2,1)["style"],{})
        with self.book.stream_workbook() as stream:
            cells=[cell for _,rows in stream for cell in rows];cells[0]["style"]["italic"]=True
        self.assertEqual(cells[1]["style"],{})

    def test_read_encodes_cells_once(self):
        self.store(*((row,col,str(row*col),"auto") for row in range(1,51) for col in range(1,11)))
        for mode,_,_ in MODES:
            with self.subTest(mode=mode),patch.object(engine,"encoded",wraps=encoded) as calls:
                self.assertEqual(len(self.read(mode,50,10)["cells"]),500)
                self.assertLess(calls.call_count,20)


if __name__=="__main__":unittest.main()
