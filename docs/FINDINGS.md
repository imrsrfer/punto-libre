# What the installed program is, and why it was not relicensed

**Date of assessment:** 2026-12-17 · **Target:** `C:\Program Files (x86)\AbarrotesPDV`

## Short answer

The installed application is **Eleventa® Punto de Venta MonoCaja**, a signed commercial product from **BAMBU CODE, S.A.P.I. de C.V.** Nothing in the installation grants the operator the right to change its license, and the vendor's own terms explicitly reserve ownership and prohibit redistribution and reverse engineering. A copy of the installed terms is at `C:\Program Files (x86)\AbarrotesPDV\licencia.txt`.

Therefore I did not copy, decompile, extract, patch, relicense or redistribute the vendor's program. The deliverable in this repository is a separate, original implementation under the MIT license. It is not a fork of Eleventa.

This is an engineering and provenance assessment, not legal advice. If the operator believes a mandatory-law right or a separate written agreement permits a particular act, a qualified Mexican lawyer should confirm that before any decompilation or redistribution.

## Observed artifact facts

These facts came from ordinary read-only inspection on the operator's computer: file metadata, the PE header, the Authenticode status reported by Windows, and the installed license text.

| Fact | Observation |
| --- | --- |
| File | `C:\Program Files (x86)\AbarrotesPDV\Abarrotes.exe` |
| Size | 51,703,568 bytes |
| Last write time | 2026-09-22 13:02:22 |
| Product / description | `eleventa® punto de venta MonoCaja` |
| Company | `BAMBU CODE S.A.P.I. DE C.V.` |
| Version | `5.50.5.25` |
| Binary type | 32-bit x86 PE, Windows GUI subsystem |
| SHA-256 | `8DF79FC858226056615445A612705E3F565DE6BEC8EAD132E127DBF7480EAE22` |
| Authenticode | `Valid` as reported by `Get-AuthenticodeSignature`; signer CN `BAMBU CODE S A P I DE CV`, Chihuahua, Mexico |
| Installation | 385 files, about 149 MB, largely executables/libraries, images, reports and templates |

The installer also places a Firebird client/database (`fbclient.dll`, `PDVDATA.FDB`) and local business configuration in the program directory. Those are runtime components and operator data, not an open-source codebase. No obvious application source tree was present in the file-type inventory. The original database was not queried or copied into the new project.

## License facts

The vendor's installed terms (`licencia.txt`) state, among other things:

- The summary at line 14 says the software is the property of BAMBU CODE and that the customer acquires an end-user license to use it.
- The restrictions around lines 121–122 prohibit selling, reselling, assigning, distributing, leasing or sublicensing the product without express authorization, and prohibit reverse engineering, decompiling, disassembling or other attempts to discover source or defeat protection mechanisms.
- Section 6, around line 346, says BAMBU CODE owns the exploitation rights in the program and related material, expressly including source code, manuals and graphics.

The full text should be read in its original Spanish. Those clauses are why the installed software cannot honestly be relabeled MIT, GPL or another open-source license by this agent or by a purchaser alone.

## REA skill status

I loaded the `reverse-engineer-anything` skill and followed its first steps: identify the supplied artifact and check for a connected REA server or `rea` CLI. No REA MCP tools were advertised in this session and no `rea` command was installed. I started a workspace-local `npx rea-agents@latest` acquisition; the first attempt hit the sandbox's npm-cache restriction and the second stalled while extracting the large package. It was cancelled and its partial cache was removed.

No REA analysis operation actually executed, so I make **no claim of REA Evidence IDs, decompiler output, or reconstructed vendor source**. Once the installed terms showed that reverse engineering was not authorized, continuing to dig into the protected binary would not have been appropriate. The useful evidence here is the artifact identity plus the vendor's license, not pseudo-code.

If the operator is BAMBU CODE or has written authorization from it, the next step is different: obtain the original source/project and an explicit license decision from the rights holder. The vendor-request draft in [VENDOR-SOURCE-REQUEST.md](VENDOR-SOURCE-REQUEST.md) can start that conversation. With written authorization, analysis or an authorized source release could resume.

## What is and is not in this repository

Included:

- original Python, HTML, CSS and JavaScript written for this project;
- an MIT license and contributor rules;
- product CSV import/export, local SQLite storage, migrations from a reviewed CSV, tests and documentation;
- the names of common product columns as migration hints, including field names seen in the operator's own SQL log.

Not included:

- any Eleventa executable, DLL, installer, update file or database;
- any vendor image, logo, icon, report, ticket template or help content;
- decompiled code, disassembly, extracted strings, serial keys, license-bypass code or patched binaries;
- customer, supplier, employee or sales data from the installed system.

## Practical conclusion

The original program remains proprietary. This repository offers a transparent, modifiable alternative that can be extended and published under MIT. It is intentionally labeled version 0.1.0 because it does not yet cover electronic invoicing, accounting, users/permissions, customer credit, suppliers, weighed goods, multi-register operation or fiscal reporting. Any production migration should be piloted and the applicable tax obligations handled separately.
