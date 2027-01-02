require bpl 2
accept task as text
capture tasks from read windows cim MSFT_ScheduledTask in ROOT/Microsoft/Windows/TaskScheduler fields TaskName and State
for each row job in value tasks.rows
    if value job.TaskName equals value task
        write value job.State
        exit 0
    end
end
fail 'Task not found'
