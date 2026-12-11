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

## Keyword search (BM25)
Keyword search finds the sections that contain the same words as the question. Policy questions often depend on exact terms like amounts ("NGN 80,000"), policy codes ("FIN-01") and internal names ("PeopleHub", "TOIL"), and keyword search handles those well.

For the scoring I used the rank-bm25 library instead of writing BM25 myself. The formula is standard, and the part that actually affects the results is how the text is broken into words (the tokenizer), so that is the part I wrote myself:
- everything is lowercased
- numbers stay whole, so "80,000" becomes "80000" instead of "80" and "000" (otherwise "000" would match every amount in every policy)
- policy codes like "FIN-01" stay as one word
- words are reduced to their root (stemming), so "approve", "approval" and "approvals" all match
- common words with no meaning ("the", "is", "how", "can") are removed, but negations ("no", "not", "never") and "must", "may" and "should" are kept, because policies use them to tell rules from permissions

The stop words made a real difference. For "How many days of annual leave do I get after my probation ends?", the word "how" pushed section 1 of the annual leave policy ("This policy explains how much paid annual leave…") to first place. After removing "how" and similar question words, section 3, which has the actual answer (20 working days), came first.

Some of these rules have side effects. Keeping numbers whole made the home allowance section ("NGN 25,000 per month") match a question about a NGN 25,000 gift, only because of the amount. Stemming turns both "certificate" and "certification" into "certif", and "working" into "work". Keeping "should" added noise to "I lost my work laptop. What should I do?". None of these pushed a correct answer out of the top 5, but they are part of why keyword search can't be used on its own.

It also doesn't handle contractions: "can't" becomes "can", which loses the negation. None of the policies or test questions use contractions, so I left it as a known limitation.

## Embedding search
Embedding search finds sections that mean the same thing as the question, even when they use different words. Keyword search alone failed on questions like this:
- "I'm feeling unwell and can't come in today. Who do I tell?" Keyword search found nothing at all, and embedding search found section 2 of the sick leave policy (reporting absence) first.
- "I lost my work laptop. What should I do?" The policy says "device", not "laptop", so keyword search ranked the right section (IT policy section 2) 7th. Embedding search ranked it 2nd.

I used `BAAI/bge-small-en-v1.5` through fastembed, running locally. I chose a local model because it is the least likely to fail: there is no network call for each question, no rate limit, no outage and no model update from a provider that can change results. It keeps working whichever LLM is answering, and there is nota need for an extra API key. The model is about 65 MB and downloads once on first start. After that it loads in under a second, and embedding all 58 chunks at startup takes about 2 seconds.

I only use one embedding model, because different embedding models don't share the same vector space. A question embedded with one model can't be compared with chunks embedded with another, and similarity scores mean different things in different models.

For storing the vectors, I actually started with Qdrant. I first planned to save the embeddings to disk, but with 58 chunks, embedding them again at every startup takes about 2 seconds, so I kept everything in memory instead. Qdrant's in-memory mode then gave slightly different scores for the same question between runs (0.656359238 one time, 0.656359293 the next) and picked between tied results unpredictably, which needed extra code to work around. So I replaced it with NumPy, each chunk and the question vectors becomes normalized so their dot product which is the same as their cosine similarity becomes their score. It gave exactly the same rankings, without the workarounds and with one less dependency. Past roughly 100,000 chunks, a vector database like Qdrant would make sense again.

The BGE model developer recommended addingthe sentence, "Represent this sentence for searching relevant passages: " in front of short questions (never in front of the chunks), and they also say the best way to decide is to test both. So it is a setting, on by default, and I compare it on and off in the evaluation.

The model reads at most 512 tokens and silently cuts off anything longer. The longest chunk, with its label, is 93 tokens, so nothing is cut.

Embedding search has its own weaknesses. For "Which days am I expected to be in the office?", it read the question as being about working days and ranked the right section (remote work section 1) only 6th. It also always returns results even when nothing is really relevant: the dog question still got matches, all with scores around 0.53, compared with about 0.86 for a real match.

## Merging keyword and embedding search
Neither search works on its own. Each one failed on questions where the other succeeded:
- For "Which days am I expected to be in the office?", keyword search ranked the right section (remote work section 1) first, because the policy literally says staff are "expected in the office". Embedding search ranked it 6th, because it read the question as being about working days.
- For "I lost my work laptop. What should I do?", it was the other way round: keyword search ranked the right section 7th (the policy says "device", not "laptop") and embedding search ranked it 2nd.
- For "I'm feeling unwell and can't come in today. Who do I tell?", keyword search found nothing at all, and embedding search found the right section first.

So I run both and merge the two lists with Reciprocal Rank Fusion (RRF). Each list gives a chunk points based on its position: 1 / (60 + position). First place gets 1/61, second gets 1/62, and so on. A chunk's points from both lists are added up. RRF uses positions instead of scores because the two scores are on completely different scales (a keyword score like 9.8 and an embedding score like 0.77 can't be compared), while "1st" means the same in both lists. It keeps the gap between positions small, so being found by both searches matters more than being first in one of them.

I take the top 20 results from each search before merging. I also checked what happens when the same chunk comes from both lists: it gets one entry with its points added together, so it never appears twice.

After merging, the right section was in the top 5 for all three questions above (2nd, 3rd and 1st). Across the 12 test questions that have an answer, every required section was in the top 5 for 11 of them.

RRF has its own weakness. For the office question, a section that was 3rd in both lists (1/63 + 1/63 = 0.03175) beat the right answer, which was 1st in one list and 6th in the other (1/61 + 1/66 = 0.03154). Being consistently mediocre in both lists can beat being first in one. It also can't rescue a section that neither search ranks highly: for the hotel question, the approvals section was 7th in keyword search and 6th in embedding search, and stayed 6th after merging.

## Reranking
Merging gets the right section into the shortlist, but it can't tell which section actually answers the question. The policies are full of sections on the same topic that answer different questions: section 1 of the travel policy ("Approval", before booking) and section 3 of the expense policy ("Approvals", for claims); the 30-day deadline for expense claims and the "before the 20th" payroll cut-off; carrying leave over and leave paid out when you leave.

A cross-encoder reranker reads the question and a chunk together and gives one score for how well that chunk answers the question. Embedding search compares the question and each chunk separately, so it measures "same topic". The reranker can notice that "I lost my laptop" matches "Report a lost or stolen device". I rerank the top 10 merged results and keep the top 5.

I used `Xenova/ms-marco-MiniLM-L-6-v2` through fastembed, which is small (88 MB). I found that `bge-reranker-base` is usually more accurate but about 1 GB, and the 88 MB model alone took about 3 minutes to download on my connection. Reranking adds about 0.25 seconds per question.

Where it helped:
- "Which days am I expected to be in the office?": merging ranked the right section 2nd, and the reranker put it 1st, with a score of 3.03 while every other score was negative.
- "I lost my work laptop. What should I do?": it moved the right section from 3rd to 2nd.
- "I'm feeling unwell and can't come in today. Who do I tell?": it removed an unrelated IT section, and the top 5 were all sick leave sections.

Where it hurt:
- Questions with two parts. It gives each chunk one score for the whole question, so a section that answers only one part loses. For the certification question, the section about unused leave on leaving dropped from 2nd to 4th.
- Money amounts. For the gift question, the hotel question and the certification question, it pulled the home allowance section ("NGN 25,000 per month") into the top 5, a section unrelated to all three, apparently because it is full of NGN amounts.

Its scores also can't be used to decide when to refuse. The pension question has no answer in the policies, yet its top score (−2.75) was higher than the score of the correct answer to the laptop question (−8.86). The scores only mean something compared with other chunks for the same question.

Overall, the reranker doesn't change what gets into the top 5: with or without it, every required section was in the top 5 for 11 of the 12 answerable questions. It does improve the order, putting the best section first for 11 questions instead of 10. I kept it on for now, because it fixes the order where merging gets it wrong, and it can be switched off with `RERANK_ENABLED`. The final decision will come from the evaluation, by comparing how many answers are correct with it on and off.

## Things I found and my proposed fixes
### Questions with two parts
"I stayed in a hotel costing NGN 70,000 per night on a domestic work trip. Is that within the limit, and who needs to approve my claim?" needs two sections: the hotel limit (travel policy section 4) and the approvals (expense policy section 3). The hotel limit was always 1st, but the approvals section was never in the top 5: 7th in keyword search, 6th in embedding search, 6th after merging and still 6th after reranking. Almost every word in the question is about the hotel, so that part seems to drown out the second one.

I tested a few ways of splitting the question:
- The hotel part on its own: the hotel limit came 1st.
- "Who needs to approve my expense claim for a NGN 70,000 hotel stay?": the approvals section came 1st.
- A plain split, "who needs to approve my claim?": the approvals section wasn't in the top 5 at all. On its own it is not clear, because three policies have approval rules (travel, learning and expenses).
- The second part with the first sentence added back: the approvals section came 4th, because the hotel words took over again.

So splitting works, but only if each part keeps the context that matters and drops what doesn't, which simple rules can't do. My likely fix is to have the LLM rewrite a question like this into standalone sub-questions, search for each one and combine the results. I wrote the working version by hand, adding "expense" because a hotel cost on a work trip is an expense claim, so the LLM has to make the same inference. This is not built yet. It needs the LLM client, and I will test it on this question once it exists. But i have another concern which is that doing that will add more latency to the request cycle

### Sections that help but aren't required
For "A supplier sent me a gift worth NGN 25,000. Can I keep it?", section 2 of the gifts policy fully answers it: gifts above NGN 15,000 must be declared to Compliance within 5 working days, and Compliance decides. Section 1 (the principle that gifts must not influence business decisions) is helpful context, but it didn't appear after reranking, because the reranker only scores how directly a section answers the question. One idea is to give the LLM the whole policy that the top sections came from, since each policy is only about 200 words. I haven't decided on this yet.

### Search can't decide when to refuse
Search always returns something, even for questions the policies don't answer. For "Can I bring my dog to the office?", every embedding score was around 0.53 and every reranker score around −11. For the pension question, the top reranker score (−2.75) was even higher than the score of the correct answer to the laptop question (−8.86). So no score threshold can tell an answerable question from an unanswerable one. Refusing has to be decided by the LLM reading the retrieved sections.

### Traps for the answer step
Search ranked these correctly, but the LLM will see the wrong section next to the right one:
- Carrying over annual leave: the sick leave section saying "unused sick days cannot be carried over" ranks 2nd.
- Requesting an international trip: the annual leave section saying requests need "10 working days in advance" ranks 2nd.
- The expense claim deadline: the section saying claims "submitted before the 20th" are paid that month ranks 2nd, very close.
- The NGN 25,000 gift: the answer is "not automatically", not "yes".
