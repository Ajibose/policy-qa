This document records the design decisions i made behind this project: the context, the options considered, what was chosen and why, and the likely consequences. It grows step by step with each implementation adding more

## Stucture aware chunking
One thing i noticed about the policy files is that they all follow the same format: all documents are markdown files with the same strcuture; a disclaimer at the top(which is skipped when reading the files), an H1 header which tells the document code as how other documents refer to it, the department that owns the file and the date it was effected. After that, the content is split into numbered sections like `## 1. Approval` and `## 2. Booking`.

This matches what the API contract asks for which is that every citation has to give the section number from the heading, e.g. "4" for `## 4. Accommodation`.

I considered three ways to chunk the documents:
- fixed-size chunks, cutting the text every N words
- one chunk per section
- one chunk per section, with fallbacks for anything that doesn't fit the expected structure style

I went with the third. Each `##` section becomes one chunk. If a section is longer than 300 words, it is split at sentence boundaries, and every part keeps the same section number. If a document has no `##` sections at all, it falls back to size-based chunks.

The main reason is that each chunk is exactly the thing that gets cited, so the section number is always known. Each chunk is also about one topic, which makes search more accurate. And the headings carry meaning the text alone doesn't. In the travel policy, section 5 (per diem) says "Domestic travel: NGN 30,000 per day", while section 2 (booking) also starts with "Domestic travel" ("must be requested at least 7 days before departure"). Without its heading, the first line could be read as a hotel cost or a flight budget.

The downside is that this depends on the template. Documents with a different structure are handled less precisely.

With the current files, this gives 58 chunks: 48 sections plus 10 header chunks. The longest section is 65 words, so nothing needed splitting. The 300-word limit is provisional. It has to stay below what the embedding model can read, and I'll confirm it in the retrieval step.

## Keeping chunks as exact copies of the file
Another thing that shaped the chunking is how citations are checked. The API contract says every quote must appear word for word in the policy file, and the graders check this automatically. Markdown symbols (`**`, `#`, `-`) and extra spaces are ignored, but any change to the actual words, numbers or punctuation fails. It didn't say exactly how the checker works, so I didn't want to depend on guessing it.

So every chunk keeps its text exactly as it is in the file, including the `-` bullets and the `**` bold markers, together with its start and end position in the file. Cutting the file at those two positions always gives back exactly the chunk's text, and the tests check this for every chunk.

Each chunk also has a second text that is only used for search. It has the document title and section heading added in front, and the Markdown symbols removed. It is never used for quotes.

For example, the chunk for section 4 of the travel policy contains `Domestic hotels: maximum **NGN 80,000 per night**.`, exactly as in the file and exactly like the example quote in the contract. When the answer step needs a quote later, it takes it from this exact text, so it passes the check whatever the checker does with the Markdown symbols.

I store the positions and not just the text for three reasons:
- it makes "exact" something a test can prove
- the size-based chunks used for the comparison can work out which sections they overlap
- if citations later point to single sentences, each sentence can be traced back to its exact place in the file

The cost is that the parser has to keep track of positions carefully. These tests are also what caught a bug where heading lines like `## 4. Accommodation` were being cut in the middle.

## Adding a label to each chunk for search
Many chunks don't say what they are about on their own. Section 3 of the expense policy just says "Items up to NGN 50,000: line manager approval. Items above NGN 50,000: line manager and Finance approval." It never mentions expenses or claims. If someone asks "Who approves my expense claim?", search could easily miss it, because the words that connect the question to this section are only in the document title and the heading.

So the search text of every chunk starts with a label made of the document title, its policy code and the section heading, for example `Expense Reimbursement Policy (FIN-01) › 3. Approvals`. The label is only added to the search text. It is not in the chunk's real text, so it never ends up in a quote.

The label can be switched off with the `CHUNK_PREFIX` setting. I did that so i could measure whether it actually helps or not. In the retrieval step I compare search results with the label on and off.

When the label is on, the size-based chunks used for the comparison only get the title and code (for example `Business Travel Policy (FIN-03)`), without a heading. One of those chunks can cover several sections, so giving it one section heading would be wrong decision.

A possible downside is that every chunk from the same document now shares the same title words, which could make sections of the same policy look more alike to each other. The measurement will show whether that matters or not.

## Making the header line citable
Every policy has a line under its title with the policy code, the version, the date it took effect and the department that owns it, for example `**Kestrel Nova Ltd · Policy FIN-03 · Version 4.1 · Effective 1 January 2026 · Owner: Finance**`. This line is not inside any numbered section, but it helps answers  questions like "When did the remote work policy take effect?" or "Who owns the expense policy?".

I had three options: ignore the line, make it a chunk that can be cited, or only use it as background information. Ignoring it means those questions get refused even though the answer is in the document, which would count as a wrong refusal.

So the header line becomes its own chunk with section "0". Its text is copied exactly from the file, so a quote from it passes the check. The parser also reads the code, version, date and owner from it, and the code is how references like "FIN-01" in other documents get linked back to the right file.

The risk is that the contract describes the section as the number from the heading, and "0" has no heading. A checker that only accepts `## N.` numbers could reject it. That's why it can be switched off with the `CITE_HEADER` setting, and the README will explain what "0" means.

For a document without any `##` sections, the first paragraph is only treated as the header if it actually contains this kind of information (a policy code, version, effective date or owner). Otherwise there is no header chunk.

## Documents that don't follow the template
All 10 current policies use numbered `## N.` headings, but someone could add a document with a different structure later. The contract expects the section to be the number from the heading, so I needed a rule for what to put there when there is no number.

The rule is:
- a numbered heading like `## 4. Accommodation` (or `## 4) Accommodation`) gives "4"
- a heading without a number, like `## Accommodation`, gives the heading text, "Accommodation"
- a document with no `##` headings at all gives "" (empty), and its whole body is split into size-based chunks
- smaller headings like `### 4.1 Domestic` stay inside their top-level section, because the contract asks for the top-level number
- only `.md` files are read; anything else in the folder is skipped with a log message

The idea behind it is that the system never invents a section number that doesn't exist in the file. Whatever it cites, a reader can find in the document.

The downside is that heading text and "" don't look like the numbers the contract describes. Documents that use other heading levels for their sections (for example `#` instead of `##`) also go to the size-based fallback, and a `##` line inside a code block would be read as a heading. None of the current files have these shapes, so these cases are covered by tests with made-up documents.

## Recording cross-references between policies
Some sections don't state a rule themselves, they point to another policy. Section 6 of the travel policy says "Travel costs not booked by the Travel Desk (for example taxis) are claimed under the Expense Reimbursement Policy (FIN-01)", and section 4 of the remote work policy says "See also the IT Equipment and Security Policy (IT-01)".

I asked myself what happens when search returns a chunk like travel section 6. If someone asks "I took a taxi to the airport for a work trip. How do I claim it, and by when?", that chunk only says to use the expense policy. The actual rules (submit in Spendly, within 30 days, with a receipt) are in section 2 of the expense policy, which might not have been retrieved. On top of that, "FIN-01" is not in any file name, so the system has no way to know which file it means unless it reads the header lines.

I considered relying on search to find the other section anyway, following the reference, or just telling the user where to look. I went with following the reference.

In this step, the parser does the first half. It reads each document's code from its header line (FIN-01 is `05_expense_reimbursement_policy`), then looks in every chunk for codes like FIN-01 and for the exact titles of other policies, and records them as links. A code that doesn't match any file is logged and ignored, and a document's own code doesn't create a link. With the current files there are exactly two links: remote work section 4 to the IT policy, and travel section 6 to the expense policy.

The second half, actually following the links during search, comes in the retrieval step. The plan is one hop only and a few extra chunks at most, with the reranker filtering out linked sections that don't help.

The downside is that only exact codes and titles are detected. A sentence like "see the expenses rules" would not be linked.

## Setting up a comparison for the chunking
"structure-first chunking is better" is easy thing to say, but I want to be able to show it with numbers, so I compare it against the simplest alternative which is fixed-size chunks that ignore the document structure.

With the `CHUNKING_STRATEGY=size` setting, the documents are cut into windows of about 120 words that overlap by about 20 words, ignoring the sections completely. This is only for the comparison. It is never used to answer real questions.

The windows come from the same splitter that handles documents without `##` sections, so the comparison cost very little extra code, and the fallback gets tested on the real files as well. The splitter never cuts in the middle of a sentence, so I describe these as "size-based (sentence-aware)" chunks.

Because a window ignores sections, it records which sections it overlaps. For example, one window of the travel policy covers sections 3, 4, 5 and 6. The measurement needs this to tell whether the right section was found. When the label is on, these windows only get the document title and code, since they don't belong to one section.

With the current files this gives 21 windows, compared with 58 structure-first chunks. The label can also be switched on and off with `CHUNK_PREFIX`, so the comparison covers both the chunking and the label. The actual measurement happens in the retrieval step, and the numbers will go in the README.
