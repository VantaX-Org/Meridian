"""In-memory DuckDB tables of the attribute tests: the sealed tables under the names the pipeline views read."""
import duckdb


def _con(n_class=400, held=300, extra_text=None):
    """Class C1 of 400 materials; 300 hold COLOUR (RED or BLUE), 100 have a gap. M0001 stores BLUE, its text says RED."""
    c = duckdb.connect()
    c.execute("CREATE TABLE attr_kssk (OBJEK VARCHAR, MAFID VARCHAR, KLART VARCHAR, CLINT VARCHAR)")
    c.execute("CREATE TABLE attr_inob (CUOBJ VARCHAR, KLART VARCHAR, OBTAB VARCHAR, OBJEK VARCHAR)")
    c.execute("CREATE TABLE attr_ausp (OBJEK VARCHAR, ATINN VARCHAR, ATZHL VARCHAR, MAFID VARCHAR, KLART VARCHAR, ATWRT VARCHAR, ATFLV DOUBLE, ATFLB DOUBLE)")
    c.execute("CREATE TABLE attr_cabn (ATINN VARCHAR, ATNAM VARCHAR, ATFOR VARCHAR, ANZST INT, ANZDZ INT, MSEHI VARCHAR, ATEIN VARCHAR, ATSON VARCHAR, ATINT VARCHAR)")
    c.execute("CREATE TABLE attr_cawn (ATINN VARCHAR, ATZHL VARCHAR, ATWRT VARCHAR, ATFLV DOUBLE, ATFLB DOUBLE)")
    c.execute("CREATE TABLE attr_klah (CLINT VARCHAR, KLART VARCHAR, CLASS VARCHAR)")
    c.execute("CREATE TABLE attr_makt (MATNR VARCHAR, SPRAS VARCHAR, MAKTX VARCHAR)")
    c.execute("CREATE TABLE attr_mara (MATNR VARCHAR, GROES VARCHAR, WRKST VARCHAR, NORMT VARCHAR, FERTH VARCHAR, ZEINR VARCHAR, "
              "BRGEW DOUBLE, NTGEW DOUBLE, GEWEI VARCHAR, LAENG DOUBLE, BREIT DOUBLE, HOEHE DOUBLE, MEABM VARCHAR)")
    c.execute("INSERT INTO attr_cabn VALUES ('0000000100', 'COLOUR', 'CHAR', 10, 0, NULL, 'X', '', '')")
    c.execute("INSERT INTO attr_cawn VALUES ('0000000100','1','RED',NULL,NULL), ('0000000100','2','BLUE',NULL,NULL)")
    c.execute("INSERT INTO attr_klah VALUES ('C1', '001', 'VALVES')")
    for i in range(1, n_class + 1):
        m, cu = f"M{i:04d}", f"{9000 + i}"
        c.execute("INSERT INTO attr_kssk VALUES (?, 'O', '001', 'C1')", [cu])
        c.execute("INSERT INTO attr_inob VALUES (?, '001', 'MARA', ?)", [cu, m])
        c.execute("INSERT INTO attr_mara (MATNR, GEWEI) VALUES (?, 'KG')", [m])
        c.execute("INSERT INTO attr_makt VALUES (?, 'E', ?)", [m, extra_text(i) if extra_text else "BALL VALVE RED 2,5 kg"])
        if i <= held:
            c.execute("INSERT INTO attr_ausp VALUES (?, '0000000100', '1', 'O', '001', ?, NULL, NULL)",
                      [cu, "BLUE" if i == 1 else "RED"])
    return c
