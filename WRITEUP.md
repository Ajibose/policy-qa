# Write-up
This document covers where my policy Q&A assistant failed, what I would improve and its known limitations. In the final run it answered 11 of the 12 answerable questions correctly and one partially and refused all 3 unanswerable ones, but it didn't get there on the first try, and some answers still read badly. The reasons behind every decision are in [DESIGN.md](DESIGN.md).

## Where it failed
1. After finishing the implementation of retrieval part, I decided to see how it does on the 15 questions given.
When I gave it the hotel question "I stayed in a hotel costing NGN 70,000 per night on a domestic work trip. Is that within the limit, and who needs to approve my claim?", which is a multi-question statement, I found out that the top-5 chunks contains chunks that answer only the first part of the question, the system did not  retrieve chunks that answer the second one within the top-5. The chunk that could answer that was ranked 6th in the reranker result as well as dense and hybrid result while it was even worse in the keyword search with it being ranked 7th.

When I run the full evaluation after building the answer part, the response from the model did say that the pay was within the NGN80,000 limit, but it did not say who has to approve the claim which is consistent with the result I got from the retrieval step. In fact it did even worse by saying the policy documents do not contain such information which made me mark that question initially as partially correct.

Response from the model:
```
Yes, NGN 70,000 per night is within the limit, since domestic hotels are capped at NGN 80,000 per night. The policy documents do not say who needs to approve your claim.
```

My first idea from the retrieval step was to have the model split a question like this into two separate questions with each question part keeping the context it needs and search for each question which I indeed tried by hand and it worked by putting the most relevant chunk for each question in rank 1 of their corresponding results. But doing that will add more overhead which adds one more model call, so more time would be needed. So instead of doing that, I tried experimenting by sending the top 5, top 6 and top 10 from the retrieval to the generation model and observed how they behaved. At 6 and 10, all 12 of the questions were correct, and 10 added nothing, so I chose 7 for one place of room.

2. For the question "The company paid NGN 300,000 for my certification. If I resign 8 months after finishing it, what do I owe, and what happens to my unused annual leave?", the generation model was checking the conditions out loud in the response with things like "Wait: the cost is above NGN 200,000..." and "...threshold? No:...". The facts were right but nobody would be interested in reading an answer like that, that seems like one was saying his inner monologue out loud. Though it only happened in this question which is the only one with two conditions to check (above NGN200,000 and within12 months).

To fix this, I first tried to raise the effort but that did little to no help. I got 1 clean answer out of 3 at low and also 1 out of 3 at medium. Then I decided to add a rule to the prompt telling the model to give the result first and not to correct itself. The first three runs were all clean, but I didn't trust the result of just 3 runs, so I ran it 10 more times and got 7 clean out of 10 which means I was right to trust my instinct on the 3 runs.

When I read the 10 answers, I noticed that the 7 clean ones started with the conditions and ended with the result while all the 3 tangled ones started with the result and then checked it again. So the rule I added was actually the one that was pushing the model towards that failure. I then changed it to first say how the person's situation meets the condition, then give the result and that gave a clean 10 out of 10. But since that rule affects every answer, I had to run the full evaluation again as a regression test and no answer lost any fact.

3. In the final run, no answer had a wrong fact and my evaluation marks all these as correct, but some answers still read badly. For example:
- "What is my yearly budget for training and courses?" starts with "Yes,",seven though it is not a yes/no question.
- The gift answer ends with "but this is a regular gift", which the question never said. The model assumed it was not a voucher.
- The certification answer adds "The policy documents do not state the exact amount of your unused leave", which nobody asked for.
- My extra taxi question asked by when to claim, and the answer also added when it gets paid through payroll.
- My extra NGN 90,000 question got "Your NGN 90,000 stay for one night", but the question never said one night. To be fair, my own question was not clear there.

Some of these were there from the first run, like the payroll timing, and the "Yes," and the gift assumption only showed up in the final run. With one run per setting, I can't really tell if they came from the 7 sections, the new rule, or just the normal variation between runs.

4. After I finished, I ran the first test question, "How many days of annual leave do I get after my probation ends?", 10 times in a row, and it was refused 3 times out of 10, even though search puts the right section first. My results.csv had marked it as correct, because in that run it was answered. The shorter "How many days of annual leave do I get?" was refused 8 times out of 10. The question doesn't say how long the person has worked there, and instead of covering each case like the prompt asked, the model sometimes refused. The prompt had a rule for this but no example of it, since its two examples only showed a plain answer and a refusal. So I added a rule saying never to refuse because a personal detail like length of service is missing, and a third invented example, about lockers, that answers each case. After that, both questions were answered 10 times out of 10, the pension, dog, stock options and visa questions were still refused every time, and a question about lockers was refused too, so the example doesn't leak. The full evaluation still gave 12 correct answers and 3 correct refusals. That fix then made the hotel question say approval "depends on the claim amount" 9 times in 10, even though the question gives the amount, so I added "if the facts in the question already settle which case applies, give only that result", which brought it down to 2 times in 10. A single run couldn't have shown this failure, which is why running each question several times is on my list below.

## Known limitations
- Two-part questions depend on the extra room from sending 7 sections, and 7 was chosen from one question. The reranker scores the whole question as one topic, so the section for the second part can sink, like the unused leave section for the certification question, which dropped from 2nd to 4th.
- Nothing in the code proves the answer text matches its quote. The code checks that every citation points to a real sentence, but an answer could cite a real sentence and still say something else. The prompt resists that and my tests didn't catch it happening, but nothing checks it.
- The evaluation is small: 15 questions plus my 7 extra ones, and one final run. The outcomes come from a rubric I wrote, so they are my judgement, and I read every answer myself.
- Some things I designed for but didn't prove. The title label on chunks and the query instruction show no measured gain on these questions, cross-references are recorded but not followed, and section "0" for the header line is my own convention, since the contract only talks about numbered headings.
- There is only one model provider, so an Anthropic outage means 500 errors until it's back.
- The policies are loaded once at startup, so changing a policy needs a restart, and search runs in memory, which is fine for 58 chunks but not for thousands of documents.

## What I would improve
- Split two-part questions. I would have the model rewrite a question like the hotel one into standalone sub-questions with each keeping the context they need, search for each one and send the sections from both. My hand test showed it works. It adds one model call, so I would only do it for questions that look like they have two parts, run the searches at the same time, and fall back to the original question if the rewrite fails.
- Give the model a separate field to work through the conditions before it writes the answer. The prompt rule fixed the certification answers in my runs, but a rule can push the model the wrong way, as my first one did. A separate field would keep the checking out of the answer itself, and the person would never see it.
- Check that the quote supports the answer, with a second model call that reads the answer and its cited sentences. It would only run when the model answers, since a refusal has nothing to check.
- Fix the style problems with prompt rules, like "only start with Yes or No for a yes/no question" and "don't add anything the question didn't ask for", but only together with the next point, so I can see if a new rule breaks something else.
- Test more. More two-part questions, and each question run several times instead of once, so I can count how often an answer is clean and separate a real change from normal variation between runs.
