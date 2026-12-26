# The model is one node

I kept waiting for one of the AI labs to build Exograph. Partly because I thought it was an obvious thing to want. Mostly because the labs themselves are such good examples of why it matters.

## An AI lab is a remarkable intelligence

Look at what it takes to improve a model. Someone notices a strange behavior. Someone else figures out how to reproduce it. A third person has seen it before and knows which training run to look at. An engineer turns the observation into an evaluation. Months later, that evaluation catches the same problem in a model none of those people worked on.

Who learned something?

The person who noticed the problem did. But so did the lab. You can tell because the lab’s behavior changed, and it can keep doing the right thing long after the people involved have left.

I think a good organization can be more intelligent than the sum of the people in it. And you can put those same people in a different organization and get a much worse result. If you’re trying to understand the difference, at some point you have to stop studying the people and start looking at the relationships between them.

## The singularity I think we’re living through

When people talk about the singularity, they often ask when a model will be smarter than a human being. I suspect we’ve already crossed that threshold. But even if I could put an exact date on it, I’d still have trouble telling you what changed that day.

*The intelligence being trained went to work for the intelligence doing the training.*

Go back to the failure the researcher spotted. A statistical model can sift through millions of previous runs to find where the pattern first appeared. A language model can read the notes from that week and suggest an explanation. A deterministic program can replay the failing case against two versions of the code. The researcher can look at the result and realize the test is measuring the wrong thing.

Now the lab has a better test. It uses that test to train a better model. That model goes to work in the lab, helping design the next test.

When I say the model is one node, I’m talking about the network the neural network belongs to. Follow those connections out of the lab and you get to the people who use the model, the software they build with it and the things they discover that nobody at the lab thought to look for. Some of those discoveries make their way back into the next generation of models.

## What makes intelligence compound?

Imagine the researcher’s insight stays in a private conversation. Tomorrow the lab can run a million more evaluations, faster than ever, and they’ll all measure the wrong thing.

Now imagine the researcher records what the test missed, links it to the affected runs and shows how to reproduce the problem. Someone working on a different model can use that discovery to question a result the researcher has never seen.

The researcher had the same insight in both cases. In one, its value ended with the conversation. In the other, its value can keep compounding every time someone builds on it. I think the speed at which the whole network gets smarter depends on how effectively its members can share what they learn.

The labs already put large groups of agents to work in parallel. What I want is for the hundredth agent to benefit from something the third one discovered, even if they work months apart, use different models and never speak to each other.

Of course, a mistake can travel just as far.

## Five agents agree. How many observations do I have?

Suppose five agents tell me a change improved a model. I’d like to know whether they ran five independent evaluations or all read the same paragraph in a report.

A search for the change might turn up five convincing answers in either case. To tell the difference I need to be able to follow each answer back to its source. That history is called provenance.

Now suppose someone finds a bug in the evaluation. I want to follow those same connections in the other direction. Which conclusions rested on that result? Which have independent support? Which decisions are worth revisiting?

This is why I started with memory. What I want to remember is the relationship between the observation, the explanation, the test and everything that followed. Lose those relationships and I’m back to asking a model to reconstruct them from a pile of text.

## Why I’m building Exograph

The labs already ship memory. I like being able to pick up a conversation without explaining myself all over again. Where that memory falls short for me is precisely where the work gets interesting.

Suppose I ask Claude to investigate a problem, Codex to implement a fix and a test runner to check it. Six months later I want to know why we chose that fix. Which part was my decision? Which part was Claude’s best guess? What did the test actually establish? I need the next tool I use to be able to follow that history, even if it comes from a lab I’ve never used before.

I don’t get that kind of provenance across tools from the built-in memories I’ve tried. And I’m already using several of these systems at once. I run into the boundaries between them every day, long before I consider switching providers.

That strikes me as a particularly powerful form of vendor lock-in. Every time I teach an assistant something useful, I make it a little more expensive to leave. Given enough time, I might find myself choosing a model because of what it remembers about my work, even when I’d prefer a different model for the job.

I want that investment to compound in the organization that did the work. I think every organization will need a memory it can bring to whichever tools it chooses. I still expect the labs to offer something like this soon. I’m building Exograph in the open because I want to use it now and learn from other people trying to solve the same problem.

Today, Exograph lets people and agents record what they know, distinguish an inference from a decision, cite sources and follow corrections. A claim about code can point to a particular function at a particular commit. I can change the model I’m using and keep that history.

Eventually I want independently run Exograph nodes to connect. A research group could publish a result and an engineering team could link a design decision to it without giving the researchers access to its internal discussions. If the result changed, the engineering team would have a way to find the work it needed to reconsider.

At enough scale, I think that starts to look like a distributed knowledge graph of the world. People could disagree about what an observation means and still share the observation. In fact, that’s one of the things I’d most like to preserve.

## The question nobody asked

Disagreements are also where I’d look for the next experiment.

Go back to the lab one more time. Two teams get the same surprising result. They used different models, so it looks like one team has confirmed the other. But both relied on the same test. What happens if they change the test?

If both teams cite that test in the memory they share, Exograph can already show you both results. You still have to think to look. What I want next is for Exograph to spot the connection, ask for the experiment and bring the result back to the people whose decisions depend on it.

I’m starting with the decisions. If two agents disagree about something a team is about to act on, I want Exograph to propose the test that would tell them apart. A third agent repeating the first one’s source shouldn’t break the tie. The team should set the rule for who does. Sometimes that’s an independent reviewer. Sometimes it has to be a person, and no agent should be able to stand in for them. Whatever they choose, the observations stay as they were recorded and so does the argument that lost.

Some of the best questions don’t belong to a decision yet. A lab with machines sitting idle overnight could use them to explore, or set aside a budget for it. I want that to be off until somebody turns it on. It should stay off when there’s nothing to spare and no budget, or when Exograph can’t tell. It should make way as soon as the lab needs its machines back. Most nights the right answer may be that there’s nothing worth asking.

The lab would decide which notes Exograph can read, whether any of them go to a model and which experiments it may ask for. Asking wouldn’t give it permission to run one, and a finished experiment wouldn’t change anybody’s decision by itself.

Exograph doesn’t ask questions or settle disagreements yet. What I have today is the record both depend on, where an observation, a guess and a disagreement can each keep their own source.

I said the lab learned something when its behavior changed. I think it learns the most when someone finds a better question to ask. I’d love for the memory to be the one that finds it.
