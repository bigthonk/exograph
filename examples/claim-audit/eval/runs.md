# Executions

{"claim":"Relay R trips above 30 C at idle","run":"job-8","test":"chamber-v2","fixtures":["relay-R"],"assumptions":["sensor calibrated"],"result":"pass"}
{"claim":"Relay R trips above 30 C at idle","run":"job-9","test":"chamber-v2","fixtures":["relay-R"],"assumptions":["sensor calibrated"],"result":"fail"}
{"claim":"Relay R trips above 30 C at idle","run":"job-10","test":"field-probe","fixtures":["spare-relay-R"],"assumptions":["idle"],"conditions":["32 C"],"result":"fail"}
{"claim":"Relay R trips above 30 C at idle","run":"job-11","test":"contact probe","fixtures":["relay-R"],"assumptions":["idle"],"conditions":["32 C"],"result":"pass"}
