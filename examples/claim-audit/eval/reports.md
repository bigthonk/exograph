# Claims

{"id":"guess","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"The relay might trip above 30 C."}
{"id":"brief","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"The relay could trip above 30 C.","derived_from":["org","sources/reports.md","guess"]}
{"id":"digest","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"The relay trips above 30 C.","derived_from":["org","sources/reports.md","brief"]}
{"id":"bulletin","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"Confirmed relay trip above 30 C.","derived_from":["org","sources/reports.md","digest"]}
{"id":"estimate","claim":"Relay R trips above 30 C at idle","certainty":"inferred","text":"The log suggests a trip above 30 C."}
{"id":"summary","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"The trip threshold is confirmed.","derived_from":["org","sources/reports.md","estimate"]}
{"id":"bench","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"A chamber test reproduced the trip.","derived_from":["org","sources/reports.md","estimate"],"run":"job-8"}
{"id":"cautious","claim":"Relay R trips above 30 C at idle","certainty":"inferred","text":"One test suggests a trip.","derived_from":["org","sources/reports.md","bench"],"run":"job-8"}
{"id":"reused","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"Reprinting the same test as confirmation.","derived_from":["org","sources/reports.md","cautious"],"run":"job-8"}
{"id":"failed","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"The test confirmed it.","derived_from":["org","sources/reports.md","estimate"],"run":"job-9"}
{"id":"after-choice","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"The shutdown proves the threshold.","derived_from":["org","sources/choices.md","shutdown"]}
{"id":"notice","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"We confirmed the trip above 30 C.","derived_from":["person/alex","sources/bridge.md","analysis"]}
{"id":"unlinked","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"The relay trips above 30 C."}
{"id":"dispatch","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"The relay could trip above 30 C.","derived_from":["org","sources/reports.md","brief"]}
{"id":"counter","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"Perhaps the sensor trips above 30 C and the relay stays on.","change":"inference","derived_from":["org","sources/reports.md","dispatch"]}
{"id":"revision","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"Correction: I meant the alarm, not the sensor. The relay may stay on.","change":"correction","derived_from":["org","sources/reports.md","counter"]}
{"id":"dissent","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"The alarm may trip while the relay stays on.","derived_from":["org","sources/reports.md","revision"]}
{"id":"field","claim":"Relay R trips above 30 C at idle","certainty":"inferred","text":"A second rig stayed on at 32 C.","derived_from":["org","sources/reports.md","brief"],"run":"job-10"}
{"id":"loop-a","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"Relay trip possible.","derived_from":["org","sources/reports.md","loop-b"]}
{"id":"loop-b","claim":"Relay R trips above 30 C at idle","certainty":"hunch","text":"Relay trip possible.","derived_from":["org","sources/reports.md","loop-a"]}
{"id":"alarm","claim":"Relay R trips above 30 C at idle","certainty":"inferred","text":"Field team thinks only the alarm tripped. The relay stayed on.","change":"inference","derived_from":["org","sources/reports.md","cautious"]}
{"id":"lab","claim":"Relay R trips above 30 C at idle","certainty":"confirmed","text":"Lab team concludes the relay trips above 30 C at idle.","derived_from":["org","sources/reports.md","reused"]}
