# Uchuva CAD MCP — End User License Agreement

**DRAFT — prepared to accurately reflect what the software currently does, based on the
source code as of this version. This is not legal advice. Have a qualified lawyer review
this before publishing it for a paid commercial product — in particular the liability
limitation, warranty disclaimer, and any consumer-protection clauses required under
Colombian law or in the countries where your customers are located.**

---

Last updated: 2026-08-28

This End User License Agreement ("Agreement") is between you ("User") and Uchuva Lab
S.A.S ("Uchuva", "we", "us") and governs your use of the Uchuva CAD MCP plugin, the
accompanying MCP server component, and related files (collectively, the "Software").

By installing or using the Software, you agree to this Agreement. If you do not agree, do
not install or use the Software.

## 1. What the Software does

The Software connects Autodesk AutoCAD to AI assistants that support the Model Context
Protocol (MCP), such as Claude Desktop. It consists of:

- An AutoCAD plugin (a .NET DLL loaded by AutoCAD) that runs a local HTTP server, bound to
  `localhost` and refuses any connection that does not come from your own computer, so it is not usable from other computers on your network.
- A local Python MCP server that bridges an MCP-capable AI client to that local HTTP server.

The Software can read information from your open drawing and, for the features you choose
to use, create, modify, or delete entities, layers, blocks, and other drawing data at your
instruction (directly, or via an AI assistant acting on your instructions through MCP).

## 2. License grant

Subject to this Agreement, we grant you a non-exclusive, non-transferable, revocable
license to install and use the Software on computers you control, for your own internal
personal or business use. A Pro license key can be activated on up to five (5) of those
computers; to move it to a new one once all three are used, contact us (Section 13).

Two tiers are available:

- **Free tier** — read-only and selection-related tools, usable without a paid license.
- **Pro tier** — write, batch, and administrative tools, unlocked by activating a paid
  license key purchased through our Gumroad store and entered in the plugin's Activate
  License dialog.

## 3. Restrictions

You may not, except to the extent applicable law gives you the right despite this
limitation:

- Reverse engineer, decompile, or disassemble the Software, or attempt to derive its
  source code, other than the parts of it (such as the MCP server) that are already
  distributed as readable source.
- Redistribute, resell, sublicense, rent, or lease the Software, or your Pro license key,
  to any third party.
- Remove or alter any copyright, trademark, or other proprietary notice in the Software.
- Use the Software to build a competing product.
- Circumvent or attempt to circumvent the license activation mechanism.

## 4. License activation and Gumroad

Pro licenses are purchased through our Gumroad store:
<https://uchuva.gumroad.com/l/UchuvaInc_AutoCAD_Claude>. Activating a Pro license requires
entering a valid license key, which the plugin verifies against Gumroad's license
verification API. While your computer is online the plugin re-checks the key's status with
Gumroad about once a day; if Gumroad confirms the key is no longer valid (for example, after a
refund or chargeback), Pro features are deactivated. Pro features also work offline, but only for
up to seven (7) days after the last successful check: if the plugin cannot reach Gumroad for
longer than that, Pro features pause until your computer is online again and the check
succeeds (this happens automatically; your license key is not affected). The free tier is never
affected. See the Privacy Policy for what is sent to Gumroad during this process.

Your purchase itself is a transaction with Gumroad, governed by Gumroad's own terms.

## 5. Your drawing data — important

The Software can permanently modify or delete entities, layers, blocks, and other content
in your DWG file when you use its write, batch-delete, or purge tools — whether you invoke
them directly or an AI assistant invokes them on your behalf via MCP. **These changes are
not tracked or reversible by the Software itself** beyond AutoCAD's own UNDO command
within the current session, and some tools default to a dry-run/preview mode specifically
because of this risk.

**You are responsible for saving, backing up, or version-controlling your drawings before
using write or batch operations.** We are not responsible for data loss, corruption, or
unintended changes resulting from use of the Software, including changes made by an AI
assistant based on ambiguous or unexpected instructions.

## 6. Third-party components

The Software includes or depends on third-party open-source components, including:

- **Newtonsoft.Json** (MIT License) — JSON handling in the AutoCAD plugin.
- **uv** — a Python package manager, bundled to set up the MCP server's environment.
- **pypdf** (BSD 3-Clause License) — joins the pages of multi-sheet PDF exports.
- The **Model Context Protocol** specification and reference libraries.

Each remains the property of its respective owners under its own license terms.

## 7. No warranty

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
PURPOSE, AND NON-INFRINGEMENT. We do not warrant that the Software will be uninterrupted,
error-free, or compatible with every AutoCAD version, configuration, or third-party AI
client.

## 8. Limitation of liability

TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, IN NO EVENT WILL WE BE LIABLE FOR ANY
INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, OR PUNITIVE DAMAGES, OR ANY LOSS OF DATA,
PROFITS, OR BUSINESS, ARISING FROM YOUR USE OF THE SOFTWARE. OUR TOTAL LIABILITY FOR ANY
CLAIM ARISING FROM THIS AGREEMENT WILL NOT EXCEED THE AMOUNT YOU PAID FOR THE PRO LICENSE
IN THE 12 MONTHS BEFORE THE CLAIM AROSE, OR USD $0 IF YOU ONLY USED THE FREE TIER.

Some jurisdictions do not allow the exclusion or limitation of certain damages, so some of
the above limitations may not apply to you.

## 9. Term and termination

This license is effective until terminated. It terminates automatically if you fail to
comply with any term of this Agreement. We may also revoke a Pro license key in cases of
fraud, chargeback/dispute, or abuse of the license terms. Upon termination, you must stop
using the Software and uninstall it.

## 10. Changes to this Agreement

We may update this Agreement from time to time; material changes will be reflected in a
new "Last updated" date. Continued use of the Software after an update constitutes
acceptance of the revised Agreement.

## 11. Governing law

This Agreement is governed by the laws of the Republic of Colombia, without regard to its
conflict-of-laws principles.

## 12. Autodesk Design and Make Marketplace terms

The Software may be distributed through the Autodesk Design and Make Marketplace as well
as directly by Uchuva. Regardless of which channel you obtained it through, the following
terms apply and are part of this Agreement:

**(a) Relationship.** This Agreement is entered into between you and Uchuva only, and not
Autodesk, Inc. or any of its affiliates, licensors, suppliers, or vendors ("Autodesk
Parties"). Uchuva, and not any Autodesk Parties, is solely responsible for the Software,
any content related to it, and any maintenance or support obligations related to it. Your
use of the Software is governed solely by this Agreement.

**(b) Warranty.** Uchuva, and not any Autodesk Parties, is solely responsible for any
warranties, whether express or implied by law, related to the Software, to the extent not
effectively disclaimed under Section 7 (No warranty) above. Autodesk Parties have no
warranty obligation whatsoever with respect to the Software, and any claims, losses,
liabilities, damages, costs, or expenses attributable to any failure of the Software to
conform to any warranty are Uchuva's sole responsibility, not Autodesk's.

**(c) Claims related to the Software.** Uchuva, and not any Autodesk Parties, is
responsible for resolving any claim of yours or of any third party relating to the
Software, including claims of (i) product liability, (ii) noncompliance with applicable
law, including consumer protection, privacy, security, and data protection laws, and (iii)
infringement or misappropriation of the intellectual property rights or other rights of a
third party.

**(d) Age.** The Software is not directed, in whole or in part, to individuals under the
age of 18. By using the Software, you represent and warrant that you are at least 18 years
of age, or the age of majority in the jurisdiction where you reside, and that you have the
right, authority, and capacity to agree to this Agreement for yourself or, if applicable,
on behalf of the company or other legal entity you represent.

**(e) Third-party beneficiary.** You acknowledge and agree that Autodesk Parties are
third-party beneficiaries of this Agreement, and that, upon your acceptance of this
Agreement (including by installing or using the Software), Autodesk Parties have the right
(but not the obligation) to enforce this Agreement against you as third-party
beneficiaries.

**(f) Publisher contact information.** See Section 13 (Contact) below.

## 13. Contact

Questions, complaints, or claims about this Agreement or the Software should be directed
to:

Uchuva Lab S.A.S.
Calle 118 # 60-40, Bogotá, Colombia
legal@uchuvalab.com
