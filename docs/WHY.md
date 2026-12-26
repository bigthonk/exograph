# The model is one node

I kept waiting for one of the AI labs to build Exograph. Partly because I thought it was an obvious thing to want. Mostly because the labs themselves are such good examples of why it matters.

## An AI lab is a remarkable intelligence

Look at what it takes to improve a model. Someone notices a strange behavior. Someone else figures out how to reproduce it. A third person has seen it before and knows which training run to look at. An engineer turns the observation into an evaluation. Months later, that evaluation catches the same problem in a model none of those people worked on.

Who learned something?

The person who noticed the problem did. But so did the lab. You can tell because the lab’s behavior changed, and it can keep doing the right thing long after the people involved have left.

I think a good organization can be more intelligent than the sum of the people in it. And you can put those same people in a different organization and get a much worse result. If you’re trying to understand the difference, at some point you have to stop studying the people and start looking at the relationships between them.

## What changes when some of the participants are models?

Much of the ambition in AI has gone into making a single model more capable. I’m interested in what happens when you take the organization itself as the thing you’re trying to make smarter.

The labs already put large groups of agents to work on problems in parallel. I can do a version of that on my laptop. What I still find surprisingly hard is getting the hundredth agent to benefit from something the third one discovered, especially if they’re working months apart, on different problems, with different tools.

That’s what I mean by *the model is one node*. A person can make an observation. A model can offer an explanation. A program can test it. A different model can use the result to challenge an assumption in another project. The capacity to do all of that belongs to the network.

## Five agents agree. How many observations do I have?

Suppose five agents tell me a change improved a model. I’d like to know whether they ran five independent evaluations or all read the same paragraph in a report.

A search for the change might turn up five convincing answers in either case. To tell the difference I need to be able to follow each answer back to its source. That history is called provenance.

Now suppose someone finds a bug in the evaluation. I want to follow those same connections in the other direction. Which conclusions rested on that result? Which have independent support? Which decisions are worth revisiting?

This is why I started with memory. What I want to remember is the relationship between the observation, the explanation, the test and everything that followed. Lose those relationships and I’m back to asking a model to reconstruct them from a pile of text.

## Why I released Exograph

I expected this kind of shared memory to become a basic part of working with AI. I wanted it to work across models and across organizations, with each participant free to choose what to share. I got tired of waiting for that to become easy, so I built the part I could use myself and released it as open source.

Today, Exograph lets people and agents record what they know, distinguish an inference from a decision, cite sources and follow corrections. A claim about code can point to a particular function at a particular commit. I can change the model I’m using and keep that history.

Eventually I want independently run Exograph nodes to connect. A research group could publish a result and an engineering team could link a design decision to it without giving the researchers access to its internal discussions. If the result changed, the engineering team would have a way to find the work it needed to reconsider.

At enough scale, I think that starts to look like a distributed knowledge graph of the world. People could disagree about what an observation means and still share the observation. In fact, that’s one of the things I’d most like to preserve.
