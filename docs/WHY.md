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

I’m building Exograph with a crew of frontier models. Sometimes I wonder how much of the agreement I see between them I’ve arranged myself.

Suppose Claude finds a bug and suggests a cause. I ask Codex to take a look. It agrees. How much that agreement means depends in part on what I put in the message. Did I send Codex the failing test alone, or did I include Claude’s explanation?

Six months from now, I want whoever is working on that code to have both. I want them to be able to run the test against the version that failed, read the argument we had about the cause and see what finally changed our minds.

That’s the memory I’m building. Exograph is open source. It lets people and agents record observations, distinguish a guess from a decision and follow a correction back to the evidence. A claim about code can point to a particular function at a particular commit. You decide which parts of that history to share and with whom.

I’m quite sure I want to save Claude’s explanation. I’m much less sure when I want Codex to read it.

## Can intelligence learn how to organize itself?

Suppose I ask you for a second opinion. Do I tell you mine first?

There are days when a sentence from you would save me six months. There are other days when I’d be grateful if you’d let me spend ten minutes with a problem before telling me what everybody else thinks.

I’d like to know how to tell those days apart.

We’ve spent an extraordinary amount of effort learning how to make individual models more intelligent. I’m interested in how much intelligence we might gain by learning how to connect them.

Imagine keeping the same people, the same models and the same budget for a year. How much better could we become at solving unfamiliar problems simply by changing what we share, when we share it and who we share it with?

And suppose we could learn how to make those arrangements better.

A team might discover that its members make better decisions when they investigate a problem independently before exchanging explanations. It might subsequently discover the circumstances under which that practice wastes everyone’s time.

Now the team has two histories worth preserving. One concerns what it learned about the world. The other concerns what it learned about finding things out.

I want Exograph to be capable of representing both.

Because if we can preserve, examine and improve the relationships through which intelligence operates, we might be able to give future generations of people and machines something considerably more valuable than a record of our discoveries.

We might give them a better way to discover things for themselves.
