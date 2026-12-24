"""The sealed tables of the attribute tests, shaped as production holds them: every column a string named
``TABLE.FIELD``. ``_con`` reads them through the projection ``columnar.table_view(bare=True)`` builds."""
import duckdb

from tests.snapshot_support import qualified

_MARA = ("GROES", "WRKST", "NORMT", "FERTH", "ZEINR", "BRGEW", "NTGEW", "LAENG", "BREIT", "HOEHE", "MEABM")


def tables(n_class=400, held=300, extra_text=None, cabn_flags=True) -> dict[str, dict[str, list]]:
    """Class C1 of 400 materials; 300 hold COLOUR (RED or BLUE), 100 have a gap. M0001 stores BLUE, its text says RED.
    ``cabn_flags=False`` leaves ATEIN and ATSON out of CABN, as an extract older than those registry fields holds it."""
    mats = [f"M{i:04d}" for i in range(1, n_class + 1)]
    cuobj = [f"{9000 + i}" for i in range(1, n_class + 1)]
    n, h = len(mats), min(held, n_class)
    cabn = {"ATINN": ["0000000100"], "ATNAM": ["COLOUR"], "ATFOR": ["CHAR"], "ANZST": ["10"], "ANZDZ": ["0"],
            "MSEHI": [None], "ATINT": [""]}
    if cabn_flags:
        cabn.update(ATEIN=["X"], ATSON=[""])
    return {
        "KSSK": {"OBJEK": cuobj, "MAFID": ["O"] * n, "KLART": ["001"] * n, "CLINT": ["C1"] * n},
        "INOB": {"CUOBJ": cuobj, "KLART": ["001"] * n, "OBTAB": ["MARA"] * n, "OBJEK": mats},
        "AUSP": {"OBJEK": cuobj[:h], "ATINN": ["0000000100"] * h, "ATZHL": ["1"] * h, "MAFID": ["O"] * h,
                 "KLART": ["001"] * h, "ATWRT": ["BLUE" if i == 0 else "RED" for i in range(h)],
                 "ATFLV": ["0.0000000000000000E+00"] * h, "ATFLB": ["0.0000000000000000E+00"] * h},
        "CABN": cabn,
        "CAWN": {"ATINN": ["0000000100"] * 2, "ATZHL": ["1", "2"], "ATWRT": ["RED", "BLUE"], "ATFLV": [None] * 2,
                 "ATFLB": [None] * 2},
        "KLAH": {"CLINT": ["C1"], "KLART": ["001"], "CLASS": ["VALVES"]},
        "MAKT": {"MATNR": mats, "SPRAS": ["E"] * n,
                 "MAKTX": [extra_text(i) if extra_text else "BALL VALVE RED 2,5 kg" for i in range(1, n + 1)]},
        "MARA": {"MATNR": mats, "GEWEI": ["KG"] * n, **{f: [None] * n for f in _MARA}},
    }


def _con(n_class=400, held=300, extra_text=None):
    from api.services import columnar

    c = duckdb.connect()
    for table, columns in tables(n_class, held, extra_text).items():
        stored = qualified(table, columns)
        c.register(f"attr_{table.lower()}__stored", stored)
        c.execute(f"CREATE TEMP VIEW attr_{table.lower()} AS SELECT {columnar.bare_select(stored.schema.names)} "
                  f"FROM attr_{table.lower()}__stored")
    return c
