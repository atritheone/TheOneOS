require bpl 2
accept manifest as file default 'manifest.json'
capture packages from read value manifest as json
let files be value packages.rows
let total be count of value files
progress start verify 'Verifying packages' total value total
for each row item in value files
    let assets be join path value script_tier and 'assets'
    let source be join path value assets and value item.name
    capture digest from hash value source
    if value digest.rows[0].sha256 differs from value item.sha256
        fail 'Package checksum mismatch'
    end
    progress advance verify 1 value item.name
end
progress finish verify 'Packages verified'
emit 'verified'
