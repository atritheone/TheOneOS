# First reading · form 1

Read each line once and choose the closest description of what it would do. If unsure, write X. Mark your first answer and move on. Do not run commands or look up their meaning.

Treat each example independently. Inputs exist and output names are unused. Assume permissions are sufficient. In a directory question, consider what happens if changing directory fails. The examples use ordinary files with newline-terminated text.

Write twelve letters in order on a separate sheet. Leave off your name.

## 1

```text
Copy-Item harbor.log extra.log
```

* **A** Rename extra.log to harbor.log. The old name disappears.
* **B** Rename harbor.log to extra.log. The old name disappears.
* **C** Make a second copy of harbor.log called extra.log. Leave harbor.log in place.
* **D** Make a second copy of extra.log called harbor.log. Leave extra.log in place.

## 2

```text
read cedar.log giving lines then remove duplicates then sort by text
```

* **A** Show the last 2 lines of cedar.log.
* **B** Return the total number of lines in cedar.log.
* **C** Show the first 2 lines of cedar.log.
* **D** Show the lines of cedar.log in alphabetical order with duplicates removed.

## 3

```text
sha256sum lilac.log
```

* **A** Calculate the SHA-256 digest of lilac.log.
* **B** Calculate the SHA-256 digest of record.log.
* **C** Test whether lilac.log is a regular file.
* **D** Return the total number of lines in lilac.log.

## 4

```text
search "INFO" in lilac.log matching case
```

* **A** Find lines of lilac.log containing INFO, respecting capitalisation.
* **B** Return the total number of lines in lilac.log.
* **C** Find only the lower-case spelling info in lilac.log.
* **D** Find lines of lilac.log containing INFO, ignoring capitalisation.

## 5

```text
(Get-Content lilac.log).Count
```

* **A** Return the total number of lines in lilac.log.
* **B** Show the first 3 lines of lilac.log.
* **C** Show the last 3 lines of lilac.log.
* **D** Show the lines of lilac.log in alphabetical order with duplicates removed.

## 6

```text
Get-Content lilac.log -Tail 3
```

* **A** Show the first 3 lines of lilac.log.
* **B** Return the total number of lines in lilac.log.
* **C** Show the last 3 lines of lilac.log.
* **D** Show the last 4 lines of lilac.log.

## 7

```text
Move-Item harbor.log extra.log
```

* **A** Make a second copy of harbor.log called extra.log. Leave harbor.log in place.
* **B** Rename harbor.log to extra.log. The old name disappears.
* **C** Make a second copy of extra.log called harbor.log. Leave extra.log in place.
* **D** Rename extra.log to harbor.log. The old name disappears.

## 8

```text
grep -inF 'NOTE' harbor.log
```

* **A** Return the total number of lines in harbor.log.
* **B** Find lines of harbor.log containing NOTE, ignoring capitalisation.
* **C** Find only the lower-case spelling note in harbor.log.
* **D** Find lines of harbor.log containing NOTE, respecting capitalisation.

## 9

```text
check file cedar.log
```

* **A** Test whether cedar.log is a regular file.
* **B** Test whether spare.log is a regular file.
* **C** Show the first 2 lines of cedar.log.
* **D** Calculate the SHA-256 digest of cedar.log.

## 10

```text
cat 'harbor file.txt'
```

* **A** Read the entire file named extra file.txt.
* **B** Read the entire file named harbor file.txt.
* **C** Show the last 4 lines of harbor.log.
* **D** Show the first 4 lines of harbor.log.

## 11

```text
read first 4 from harbor.log
```

* **A** Show the first 5 lines of harbor.log.
* **B** Show the last 4 lines of harbor.log.
* **C** Return the total number of lines in harbor.log.
* **D** Show the first 4 lines of harbor.log.

## 12

```text
cd west && touch lilac.txt
```

* **A** Try to enter west. If that fails, still try to create lilac.txt here.
* **B** Try to enter west. If that fails, skip creating lilac.txt.
* **C** Try to enter lilac.txt. If that fails, skip creating west.
* **D** Try to enter west. If that fails, skip creating record.log.
