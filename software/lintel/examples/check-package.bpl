require bpl 2
accept source as tier default '.'
change tier value source

progress start checks 'Checking the offline package' total 3
if check file 'manifest.json'
    progress advance checks 1 'Found manifest'
otherwise
    message error 'Missing manifest.json'
    exit 1
end
if check file 'assets/Welcome.txt'
    progress advance checks 1 'Found welcome file'
otherwise
    message error 'Missing assets/Welcome.txt'
    exit 1
end
if check tier 'assets'
    progress advance checks 1 'Found assets'
otherwise
    message error 'Missing assets tier'
    exit 1
end
progress finish checks 'Package files found'
emit 'ready'
