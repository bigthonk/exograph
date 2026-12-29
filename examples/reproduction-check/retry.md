# Executions

{"claim":"Saved copies after retry","run":"append","test":"retry_after_ack_loss","operation":"note_append","retry_policy":"refresh checksum then retry once","measurement_point":"after index rebuild","fixtures":["disposable note v1"],"conditions":["first acknowledgement lost"],"assumptions":["single writer"],"unit":"copies","result":"2"}
{"claim":"Saved copies after retry","run":"create","test":"retry_after_ack_loss","operation":"exclusive file create","retry_policy":"retry same create once","measurement_point":"after closing and reopening the file","fixtures":["disposable file v1"],"conditions":["first acknowledgement lost"],"assumptions":["single writer"],"unit":"copies","result":"1"}
