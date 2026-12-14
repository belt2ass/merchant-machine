# Setup Kit: everything ready to paste

Your part is ~1–2 hours, once. Everything below is written for you; you copy, paste, click.

---

## 1. Account sign-ups (only you can do these)

### Etsy shop (~45 min)
1. Go to **etsy.com/sell** → "Get started". Use your real name, ID, bank account, and tax info. Etsy verifies these; that's why it can't be automated.
2. **Shop preferences:** English, United States, USD.
3. **Shop name:** must be unique and must not include a brand. Ideas (check availability; Etsy tells you instantly):
   - `HeartfulPrintables` · `TinyHeartPaperCo` · `BrightLittleDesk`
   Pick one that's **not persona-specific**, because the shop will expand into teachers, nurses, and dispatchers.
4. **First listing:** Etsy makes you create one during setup. Use **Listing A** below (upload the files from `valentines/`).
5. **Payments:** connect your bank. **Billing:** add a card (listing fees are $0.20 each).
6. Paste the **About** and **Policies** text from section 3.

### Printify (~10 min, not needed until physical products)
1. **printify.com** → sign up → "Connect store" → Etsy.
2. In Etsy: Shop Manager → Settings → Production partners → add **Printify**.

### Etsy API access (~10 min to apply; approval can take weeks, so do it now)
1. Go to **etsy.com/developers** → sign in → "Create a New App".
2. Paste the text from section 4. Save the **keystring** (API key) somewhere private.
   **Never paste it into a chat.** The machine reads it from a `.env` file on your computer.

---

## 2. Listings (copy-paste)

Files are in `valentines/`. For each listing: Type = **Digital**, upload the PDF as the
download file and the JPG as photo #1. "Who made it" = **I did**. "What is it" = **A finished product**.
"When was it made" = **2020–2026**. Answer Etsy's AI question honestly: these were designed with AI assistance.

### Listing A: Classroom Valentine Cards ($3.49)
**Title:**
Printable Classroom Valentine Cards for Kids, Color Your Own Valentines, Class Valentine Exchange, Instant Download, Kids Valentine Cards

**Tags (13):**
classroom valentines · kids valentine card · printable valentine · color your own · valentine for class · school valentines · valentine exchange · preschool valentine · teacher printable · kids party favor · cute valentine card · instant download · valentines day kids

**Description:**
Make Valentine's Day easy! 8 printable valentine cards per page with cute, kid-friendly designs: a smiling heart, a heart planet, a lollipop, and a rainbow.

WHAT'S INCLUDED
• 1 full-color page (8 cards)
• 1 color-your-own page (8 cards): a fun classroom activity
• "To" and "From" lines on every card

HOW IT WORKS
1. Purchase and download the PDF instantly
2. Print at home or at a print shop (US Letter 8.5x11")
3. Cut along the dashed lines

Each card is 3.75" x 2.5". Print on cardstock for best results.

This is a DIGITAL DOWNLOAD. No physical item will be shipped.
For personal and classroom use only. Please do not resell or share the files.

### Listing B: Valentine Word Search Pack ($2.99)
**Title:**
Valentine Word Search Printable for Kids, 3 Levels Easy Medium Hard, Valentines Day Classroom Activity, Answer Keys, Instant Download PDF

**Tags (13):**
valentine word search · word search kids · valentines activity · classroom activity · printable worksheet · valentine worksheet · kids puzzle · teacher printable · word find · valentine party · homeschool printable · instant download · early finisher

**Description:**
A ready-to-print Valentine's Day word search pack for the classroom or home: perfect for early finishers, class parties, and quiet time.

WHAT'S INCLUDED
• Easy (10x10, 8 words, across and down)
• Medium (13x13, 12 words, including diagonals)
• Hard (15x15, 15 words, including backwards)
• Answer keys for all 3 levels

US Letter (8.5x11") PDF, print as many copies as you need for your class.

This is a DIGITAL DOWNLOAD. No physical item will be shipped.
For personal and classroom use only.

### Listing C: Valentine Bingo, 30 Cards ($4.49)
**Title:**
Valentine Bingo Game Printable, 30 Unique Bingo Cards, Classroom Valentine Party Game for Kids, Calling Cards Included, Instant Download

**Tags (13):**
valentine bingo · bingo printable · classroom party game · valentine party game · kids bingo cards · class party · valentines activity · school party game · teacher printable · bingo game kids · valentine game · instant download · room mom printable

**Description:**
The easiest Valentine's party activity: print, cut, play!

WHAT'S INCLUDED
• 30 unique bingo cards (2 per page)
• Calling cards to cut apart and draw from a bag
• Simple how-to-play instructions

Works for classrooms, homeschool groups, and family parties. Use candy hearts as markers for extra fun!
US Letter (8.5x11") PDF.

This is a DIGITAL DOWNLOAD. No physical item will be shipped.
For personal and classroom use only.

---

## 3. Shop text

**Shop announcement:**
Cheerful printables for classrooms, teachers, and the people who keep the world running. Instant downloads, ready to print.

**About (story):**
We make bright, kid-friendly printables that save busy teachers and parents time. Every design is made to print cleanly at home on regular paper or cardstock. Have a request or need a custom version for your class? Send us a message; we read every one.

**Policies:**
- *Digital downloads:* Because files are delivered instantly, we don't accept returns. If there's any problem with your file, message us and we'll make it right.
- *Usage:* Personal and classroom use. Please don't resell or redistribute the files.
- *Printing:* Colors may vary slightly by printer and paper.

---

## 4. Etsy API application text

**App name:** Shop Assistant (private)
**Describe your application:**
A private tool used only by me to manage my own Etsy shop. It creates and updates draft listings for my own products, uploads listing images and digital files, reads my shop's own listing statistics and orders so I can fulfill personalized orders, and helps me track which of my products perform well. It is not offered to other sellers or the public, and it does not collect data from other users beyond publicly available listing information.

**Will this app be used commercially?** No, it's for managing my own shop only.

(If Etsy asks follow-up questions, answer honestly. If they ask about anything not listed here, tell me and I'll help you word it.)

---

## 5. Compliance blocklist

Now lives in `config/blocklist/` (the machine loads it automatically). Add your own terms to `config/blocklist/custom.txt`.
