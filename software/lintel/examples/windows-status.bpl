require bpl 2
accept request as file
capture config from read value request as json
let query be value config.rows[0]
change tier value script_tier
exchange response using value query via run python with '-I' '-B' 'windows_status.py' with input
write json of value response.rows
