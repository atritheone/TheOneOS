# The One OS USB Updater

The Windows USB Updater installs a version-specific `.t1os` delta on an
existing The One OS USB. It does not repartition or erase the drive. The USB's
exact version must match the update's `from_version`; whether a user account has
been created does not affect eligibility.

The update manifest owns only listed system paths. Accounts, expanse data,
logs, caches, and extra files are left alone. Listed system paths are replaced
even when the user modified the old copy. The version marker at
`/the one/settings/t1osversion.txt` is committed last, after the root volume,
kernel modules, kernel, and initramfs pass verification.

## End-user files

Place these two files beside each other:

1. `The One OS USB Updater Portable.exe`
2. `The One OS <old> to <new> Update.t1os`

Run the portable executable as administrator. The archive engine required for
the transactional NTFS and EFI update is bundled in the portable executable;
WSL and other development tools are not required.

## Development

```powershell
npm install
npm run typecheck
npm run portable
```

The portable build is written to
`release/The One OS USB Updater Portable.exe`. Dependencies, Vite/Electron
output, portable binaries, and version-specific `.t1os` payloads are generated
artifacts and are intentionally excluded from Git.
