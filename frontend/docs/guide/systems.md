# Systems

A system is one SAP or cloud source Meridian reads from: ECC, S/4HANA on premise or Cloud, Extended Warehouse Management, SuccessFactors, Concur, Ariba or BTP. Meridian reads from SAP with a read-only role; live write-back is off unless an administrator turns it on (see the Approvals chapter). The system canvas is where SAP Basis connects a system, tests it, extracts with a scope, schedules extractions, loads the configuration and reviews custom objects. Open a system from its heading on the landscape or the Objects menu (`/s/{id}`); connect a new one from the Objects menu, the command line ("Connect a system") or at `/s/new`. Every system is listed at `/s`.

## The systems list

`/s` opens **Systems**, with the sentence "2 systems connected." and either "Every connection answers." or how many "cannot be reached or signed in to". **Connect a system** opens the setup. A drawing shows which systems feed Meridian (on the left) and which receive from it (on the right), each name coloured by its health. Under it, **Connection health** lists every system: name, release or type and environment, the health (**Connected**, **Degraded**, **Unreachable**, **Sign-in failed** or **Not tested**), "Last sync" with its time or "Never synced", and the reason when the connection or the last sync is not healthy. Select a row to open the system in the inspector. With nothing connected the page says "No system is connected yet." with a link to connect one.

## Connect a system

`/s/new` opens **Set up Meridian**: "Setup only reads from SAP. Nothing is written to SAP until an approved batch is sent." Six steps run down the left, each ticked when done; a later step opens once the one before it is done. On the right, **What the first run will do** counts the systems, objects, tables and policy packs applied so far.

1. **Connect SAP**: the connection form below. Saving it moves to the next step.
2. **Connect SuccessFactors**: optional. Choose SuccessFactors as the system type, or **Skip for now**.
3. **Choose objects**: the objects the SAP system offers, each with its number of tables. Tick at least one, then **Continue**.
4. **Choose policy packs**: GxP, SOX and GDPR with their authority. Ticking a pack applies it at once; untick to remove it.
5. **Schedule runs**: the rhythm, and the **Pull** picker: **Full pull** ("Pull every record of the picked objects.") or **Changes since last pull** ("Pull only what changed since the last pull."). **Save schedule** creates one schedule for each chosen object.
6. **Invite people**: an email and a role (data steward, data owner, analyst or viewer) per line, **Add another**, then **Finish setup**. Empty lines are skipped.

"Setup complete" follows: "The first run starts on the schedule you set. Open the system to start it now." **Open the system** opens its canvas.

The connection form in step 1:

1. Name the system, choose the **System type** and the **Environment** (Production, Quality, Development).
2. Fill in the connection. For ECC and S/4HANA on premise: **Host**, **Client** (3 digits), **Instance number** (2 digits) and an optional **User** ("Leave empty to use the deployment's default RFC user"), then the password under **Sign-in secrets**. Cloud systems ask for their base URL and OAuth details instead.
   When SAP is reached through a SAProuter, enter the **SAProuter string (optional)** as hops, for example `/H/router.example.com/S/3299/H/`; a router password (`/W/`) is refused, so keep it out of the string. Tick **Secure Network Communications (SNC)** to encrypt the RFC link: it asks for the **SNC partner name** (the SAP system's SNC name, from your Basis team), a **Protection level** (1 authentication only, 2 integrity, 3 privacy, 8 the system's default, 9 maximum available; empty keeps the SAP default) and an optional **Own SNC name**. The SNC library path is set on the server with `SNC_LIB`, never in the form. Every one of these fields can be changed later on the system's connection form; changing the host, client, instance number or router string asks for the password again. The password is write-only: it is never shown, never returned by the API, and the audit log stores `****` in its place.
3. For ECC, S/4HANA on premise and Extended Warehouse Management choose the **Extraction path** and the **Table reader** (see "Extraction path" below). The defaults, **Table reader** and **Deployment default**, read as before.
4. **Test connection**. A passing test reads like "RFC connection succeeded (client 100, 41 ms)".
5. **Connect system**. "You can connect now and test later. Nothing is read from SAP until you extract."

## Extraction path

How an ABAP system's tables are read, chosen in the connection settings:

- **Table reader**: "Reads each table with the table reader below. Needs read access to the tables."
- **ODP, table reader for the rest**: "Reads mapped tables through ODP providers (RODPS_REPL). Fields a provider does not carry are reported per table; other tables use the table reader." The providers are classic extractors such as `0MATERIAL_ATTR` (MARA), `0MAT_PLANT_ATTR` (MARC), `0CUSTOMER_ATTR` (KNA1), `0VENDOR_ATTR` (LFA1) and `0GL_ACCOUNT_ATTR` (SKA1), and on S/4HANA released CDS views such as `I_Product` and `I_BusinessPartner`.
- **Automatic: table reader**: "Reads with the table reader. ODP is used only when you choose it, after confirming with SAP that your licence allows it (SAP Note 3255746)."
- **OData through the SAP Gateway** (S/4HANA on premise only): "Reads through the released APIs your Gateway exposes, such as API_PRODUCT_SRV and API_BUSINESS_PARTNER, with this system's user." Enter the **Gateway base URL**; the system's client is sent as `sap-client`.

A table read with a date window, a scope or by parent keys always uses the table reader, because ODP reads a provider in full. The **Table reader** setting chooses `RFC_READ_TABLE`, `/BODS/RFC_READ_TABLE2` or `BBP_RFC_READ_TABLE`, or **Find the first available**.

Which path read each table is on the extraction job's **Tables** list (**Read through**, for example "ODP, 0MATERIAL_ATTR" or "Table reader") and on the Basis home: **Connections** shows each system's extraction path and **Last extraction** how its tables were read, such as "ODP: MARA; 4 with the table reader".

## The system canvas

The header gives the health ("Connected"), the type and protocol ("ECC, RFC"), the last extraction and its records, and the last connection test. **Test, load or extract** opens the system inspector; **Connection settings** opens the connection editor.

The banner under it says "State of the system" and puts the one thing to know in its headline: "An extraction from ECC production is running, 40% done", "The latest extraction from ECC production failed", "ECC production is connected", "The connection to ECC production has not been tested yet", or "The connection to ECC production needs attention". The line under it says when it was last extracted ("The last extraction was on 16 Oct 2026, 05:09." or "It has never been extracted."). Three figures: **Objects extracted**, **Extractions kept** ("to compare against") and **Objects scored** ("by the latest run"). Aletheia is docked on the right, as on every screen.

The four tabs follow the work with a system: **Connection** (how Meridian reaches it), **Extractions** (what was read), **Configuration** (what it holds) and **Checks and pilot** (how well the checks do on it). The page opens on **Extractions**. A tab that holds more than one part shows each under its own heading, so a screen reader can jump between them:

- **Connection**: **Connection settings** (the connection editor and, for SuccessFactors, **Extract corrections**) and **SAP interfaces** (the interface policy, the SAP calls of the last run and the interface register).
- **Configuration**: **Customising**, **Source design** and **Custom objects**, each described below.
- **Checks and pilot**: **Reference files** (the postal code and bank identifier code lists the checks use) and **Pilot** (the pilot scorecard, known issues and tuning proposals).

A link to one of the earlier tabs (`?tab=interfaces`, `?tab=design`, `?tab=custom` or `?tab=reference`) opens the tab that now holds it and moves to its heading.

- **Extractions**: "Every extraction of this system, newest first." **Read objects** reads the objects you pick, with the **Pull** picker above it (see below), a **Scope** you can split by organisation or document dates (**Documents from**, **Documents to**), **Skip records flagged for deletion** and **Analyse after reading**, which scores the new extraction when it lands. **Extract by module** does the same for the enabled modules. **Re-check objects** "Scores the latest stored extraction again. Nothing is read from SAP." The **Schedules** card lists each schedule with **Last run**, **Next run** and its pull; **Add schedule** adds one "with the pull chosen above", and each row has **Pause**, **Resume** and **Delete**.
- **Customising** (on **Configuration**): the configuration Meridian read from the system's customising tables, by area (enterprise structure, financial accounting, controlling, materials management and so on), each with "Loaded, 3 of 3 objects" and what it found, such as "4 company codes, 11 plants". **Load again**, **Discover now**, the **Drift log** and **Compare with target** (the target system chosen in the connection settings, or the SAP standard baseline). A table that could not be read says why, for example "T500P: No authorisation to read this table. The user needs read access to it."
- **Custom objects** (on **Configuration**): "Custom (Z) objects found across every connected system in this workspace, from the latest analysis." Facts (custom objects, active anomalies, ghost and dormant, mapped to standard), **Detect now**, and the registry, anomalies, ghost, dormant, drift, rules and mapping views. Open a Z object to map it to its standard equivalent or add a Z rule.
- **Source design** (on **Configuration**): the data dictionary as discovery read it from this system, against the SAP standard. Facts (SAP product and release, last discovery, tables, customer tables, customer fields, configuration read) and **Discover again** (needs the trigger sync permission). **Tables** lists each table with its description, kind and customer fields; open one to see every field here beside its SAP standard definition and check table, with the difference in words, and the standard fields this system does not have. **Configuration against standard** shows each check table's live entries against the standard list the rules fall back to, naming customer entries and missing standard entries. **Drift between discoveries** compares two finished discoveries and lists tables and fields added, removed or changed, with the old and new definition.

## Full or changes-only pull

Every place that starts or schedules a pull shows the same **Pull** picker: setup, a new system, the Extractions tab, the Extract screen, schedules under Administration and the run sheets.

- **Full pull**: "Reads every record of the chosen objects. Use it for the first pull or to rebuild the base."
- **Changes since last pull**: "Reads only the records SAP changed since the last completed pull. Much faster."

**Changes since last pull** needs a base. Until an object has one completed full pull, the choice is greyed out: "Run a full pull first. A changes-only pull builds on it."

Under the picker Meridian says what the pull will read. With nothing picked: "Pick an object to see what the pull reads." For a full pull: "Full pull of 1,204,330 rows, about 14 minutes.", with a table of **Table** and **Rows**. For changes only: "Changes only. Reads far fewer than the 1,204,330 rows in the tables." When Meridian cannot work it out: "What the pull reads could not be worked out, so it reads in full."

The run page shows how the data was read in its **Pull** tile (**Full** or **Changes only**, with "Since" the date the changes start). Its **What changed** card gives **Rows read**, **New**, **Changed** and **Removed**, and a row per table (see Runs).

## Extract with a scope

The scope narrows a pull by company codes, plants, organisations and a document date window. "Comma-separated. Empty reads all." Some objects take no organisational filter: "The chosen objects accept no organisational filter. They are read in full."

**Run analysis on ECC production** scores a stored extraction against the rules as they stand now. "Earlier scores are kept as they were."

## Look into a connected SAP system

1. **Test the connection**: open the system and select **Test connection**. A pass shows the client and the time taken; a fail names the step that failed in plain words.
2. **Browse the system**: open **Configuration**, go to **Source design** and read **Tables** to look at the tables the system holds and their fields, with the dictionary text beside each name, before you choose what to extract. Browsing reads only the structure, never the records.
3. **Pull the configuration**: select **Pull configuration** to read which plants, company codes and features are active. Rules that do not apply to your setup are then left out of the config-aware score.
4. **Extract**: on **Extractions**, pick the objects, choose **Full pull** or **Changes since last pull**, read the size under the picker, set the scope, then **Read objects**. The run appears on Runs when it finishes.

Do not start an extraction while another one is running on the same system.

## The numbers and where they come from

- **Systems connected** on `/s` counts every system; the systems that cannot be reached or signed in to are those whose health is Unreachable or Sign-in failed.
- **What the first run will do** counts what the setup has saved so far: tables are the tables of the chosen objects.
- **Records** is what the last extraction stored, across every object.
- **Configuration** counts areas loaded out of those the connector knows, for example "11 of 12 areas".
- The dry run counts rows from the last extraction of each table; a table never extracted is not counted and says so.

## Production writes

Meridian writes nothing to a production system until an administrator opens it. Every production system (environment PRD) shows a **Production writes** panel on its card at `/s` and at the top of its canvas (`/s/{id}#production-writes`): **Closed to writes** or **Open to writes**, and the last change as "Opened by admin@example.test on 30 Dec 2026, 09:42 SAST" (or "Never opened. Meridian writes nothing to this system."). The canvas adds the history of every opening and closing, from the audit log.

A person who manages systems presses **Open to writes** (or **Close to writes**). A sheet says what opening allows: write-back of approved fixes (BAPI calls and batch write-back), golden record write-back, change requests saved in SAP, and the SuccessFactors move into this instance and its undo, each still after a second person approved it. Migration loads (staging tables, S/4HANA Cloud, Ariba, Concur and Fieldglass loads) never write to a production system, open or not. The live write-back switch of the server, sandbox mode, four eyes and one send at a time are still checked before every write. Opening or closing voids every approval given before for writes to that system, because the setting is part of what an approval names; tick "I understand that earlier approvals for this system become void." before the button works. The change is recorded in the audit log with your name and the time.

When a write is refused because its target is a production system, the write-back, approval, change request or move shows the code `production_not_opened` ("Production system not open to writes") with **Open production writes on Systems** for a person who manages systems (it opens the sheet on the target system), and whom to ask for everyone else. `production_refused` means a migration load aimed at production: pick a quality or development system as the target.

## What you can do, by role

- **SAP Basis** (manage systems, trigger sync): run the setup, connect, test, rotate credentials, extract, dry run, delta, schedule, load configuration, remove a system.
- **Analyst and programme lead** (analyse, trigger sync where granted): run analysis, extract.
- **Rule maintainers** (manage rules): edit a custom object's registry entry, add a Z rule.
- **Policy packs and invitations** in the setup need manage rules and manage users; without them the step shows the refusal under it.
- **Everyone else**: read the systems list and each system.

## Keyboard

- `⌘K`, then "connect", opens Connect a system.
- In every table, `j` and `k` move and `Enter` opens.
- `Esc` closes the inspector.

## When something is wrong

- **"Sign-in refused"** or **HTTP 401**: the user or secret is wrong or expired. Open **Connection settings**, type the new values ("Stored secrets are never shown. Type new values to replace them; an empty field keeps the stored one.") and test again.
- **"No authorisation to read this table. The user needs read access to it."** Grant the RFC user read access to that table in SAP (S_TABU_NAM, or S_TABU_DIS), then **Load again**. The read-only role template is `docs/sap/authorisation-role-template.md`.
- **The Basis team refuses `RFC_READ_TABLE`**: choose another **Table reader** (`/BODS/RFC_READ_TABLE2` or `BBP_RFC_READ_TABLE`), or an **Extraction path** that does not read tables directly: **ODP** or, on S/4HANA on premise, **OData through the SAP Gateway**. The data read is the same; fields ODP cannot deliver are listed per table.
- **"RODPS_REPL_ODP_OPEN is not available on this system"**: the ODP functions are missing or not authorised. Grant `S_RFC` for function group `RODPS_REPL`, or choose **Automatic**, which reads with the table reader.
- **An OData table failed with 404**: the API service is not activated on the Gateway (`/IWFND/MAINT_SERVICE`).
- **"The table does not exist in this release. Nothing to fix."** Expected on some releases.
- **"This system is extracted but no rule has run on it. Run an analysis."** Use Run analysis.
- **"Testing, loading and extracting need the trigger sync permission on this system."** Ask your administrator for a grant on that system.
- **A schedule did not run**: due runs start within 5 minutes of their time; check Runs, Jobs for a failed extraction.
