# Executions

{"claim":"Save one decision, drop its acknowledgement and retry the same write once. Are there two durable copies?","run":"2026-03-20/job-18","test":"retry_after_ack_loss","operation":"storage-v1","retry_policy":"fresh checksum once","measurement_point":"after index rebuild","fixtures":["empty-v1"],"conditions":["client=v1","population=concurrent writers"],"assumptions":["writer-v1=instrumented-writer-v1"],"result":"duplicate_save"}
