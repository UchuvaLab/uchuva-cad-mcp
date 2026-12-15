# Privacy Policy — Uchuva Lab S.A.S. (Uchuva)

**Effective date:** October 25, 2026

This Privacy Policy explains how Uchuva Lab S.A.S. ("Uchuva", "we", "us"), a company registered in
Colombia, handles personal information on our website (uchuvalab.com) and in our software,
including the **Uchuva CAD MCP** plugin (the "Software"). It replaces all earlier versions of
our privacy policy, including the one published under the name U-CHUVA / UCHUVA INC.

**Data controller:** Uchuva Lab S.A.S., Calle 118 # 60-40, Bogotá, Colombia ·
legal@uchuvalab.com

---

## Part 1 — Our website

### 1. Information we collect
- **Information you give us:** name, email address, phone number or other contact details when
  you write to us, fill in a contact form or subscribe to updates.
- **Usage information:** pages visited, visit duration and similar browsing data, collected
  automatically through cookies and similar technologies.
- **Purchases:** products are sold through Gumroad. Gumroad collects your email and payment
  details as the seller's platform; we do not receive or store your card number. See
  [Gumroad's privacy policy](https://gumroad.com/privacy).

### 2. How we use it
- To provide and improve our products and services, process orders and licenses, and answer
  your questions or support requests.
- To analyze trends and improve the website and your experience.
- To send you communications about Uchuva, which you can opt out of at any time.

### 3. Google cookies
We use Google services such as Google Analytics, which may collect anonymous information about
your activity on our website through cookies, to analyze site performance. See
[Google's privacy policy](https://policies.google.com/privacy). You can block or delete cookies
in your browser settings.

### 4. Sharing
We do not sell your personal information. We share it only when needed to run our business —
for example with Gumroad to process a purchase, or with service providers that host or analyze
our website — or to comply with the law or protect our rights. We may share aggregated,
non-identifiable usage statistics with trusted third parties.

---

## Part 2 — The Uchuva CAD MCP plugin

### Summary
- Your drawing data never leaves your computer through the Software itself.
- The only outbound network call the Software makes on its own is to Gumroad, to verify a Pro
  license key. Only your license key and our product ID are sent, never drawing data.
- The Software contains no analytics or telemetry.
- The Software sends nothing to Autodesk and nothing to Uchuva.
- If you use the Software through an AI assistant (such as Claude Desktop), whatever that assistant
  reads from your drawing is handled by the assistant's own provider, under their privacy policy.

### What the Software does locally
The AutoCAD plugin runs a local server bound to `localhost:8767`, reachable only from your own
computer and only by software that holds a secret access token stored in your Windows profile
(web browsers and other users' accounts are refused). A local MCP server connects it to an
MCP-capable AI client running on the same machine. Neither component sends drawing content
anywhere by itself.

The Software stores these files on your computer, under `%LocalAppData%\Uchuva\AcadMcp\`:
- **`acad_mcp.log`** — a diagnostic log (startup, shutdown and errors; no drawing content) for your own
  troubleshooting. Never transmitted.
- **`license.dat`** — your Pro license state (key, whether it is active, when it was last
  checked), encrypted with Windows DPAPI so only your Windows account can read it.
- **`bridge.token`** — a random token authorizing the local MCP server to talk to the plugin.
  Never leaves your computer.

Files you ask the Software to export (CSV, PDF, PNG) are written where you choose, only to
ordinary user folders — never to system or startup folders or network paths. The uninstaller
removes the files above.

### What is sent externally, and to whom
**Gumroad (license verification).** When you activate a Pro license, and about once a day while
you are online, the plugin sends your license key, our Gumroad product ID, and a flag indicating
whether it is a new activation to Gumroad's license API (`api.gumroad.com`). Pro features keep
working offline for up to 7 days after the last successful check. We do not send drawing content,
file names, machine identifiers or any other data.

**Your AI assistant provider.** An MCP-capable AI client (such as Claude Desktop) decides what to
do with the information it reads through the local connection, which may include sending it to
its provider's servers to generate a response. We do not control, see or log this traffic.
Please review your AI client's privacy policy.

### What we do not do
- We do not collect analytics, usage statistics or telemetry from the Software.
- We do not access, upload or store your drawing files or their contents.
- We do not sell or share data from the Software, because we do not collect any beyond the
  license check described above.

If a future version adds telemetry or analytics, we will update this policy first and make it
something you can decline.

---

## Part 3 — General

### Security
We use appropriate technical and organizational measures to protect personal information against
unauthorized access, disclosure or alteration. No transmission over the Internet or electronic
storage is completely secure, so we cannot guarantee absolute security.

### Your rights
Under Colombian data protection law (Ley 1581 de 2012 and its regulations) and applicable law
where you live, you have the right to know, access, update and correct your personal information,
to request its deletion, to revoke your authorization, and to opt out of marketing messages at
any time. To exercise these rights write to **legal@uchuvalab.com**. You may also file a complaint
with the Superintendencia de Industria y Comercio (Colombia) or your local data protection
authority.

### Children
Our website and Software are not directed at children under 18.

### Changes to this policy
We may update this policy from time to time. The effective date at the top will show when it last
changed, and we encourage you to review this page periodically.

### Contact
Uchuva Lab S.A.S.
Calle 118 # 60-40, Bogotá, Colombia
legal@uchuvalab.com · info@uchuvalab.com · https://uchuvalab.com

By using our website or Software you agree to this Privacy Policy.
