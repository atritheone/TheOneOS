require bpl 2
message heading 'Lintel'
progress start scan 'Checking this tier' total 1
capture files from list files
progress advance scan 1 'Counted files'
progress finish scan 'Ready'
write count of value files.rows
