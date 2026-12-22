# Brick 1 baseline · 105 directives

> **Historical baseline · 22 December 2026.** See the [implemented shell](README.md), [current reference](reference.md) and [new VM results](release.md). Source line numbers below refer to the original checkout.

Snapshot of [the registry](../../source/build%20software/brick/brick.py#L21049) tested on 22 December 2026. This is the v1 language used for the original [design](directives.md). [Study](field-study.md) · [Plan](plan.md) · [Task comparisons](trials.md)

The table preserves all 136 declared usage forms and 79 aliases. Angle brackets mark required values and square brackets mark optional values. Each directive links to its handler. Some handlers accept other forms, and handlers can reject inputs after parsing.

**Mode** reflects the registry and known extra guards. “Yes” means eligible for headless dispatch. It does not guarantee permissions, a valid session or a working backend. “GUI” means the headless guard rejects the directive. The last column is the registry’s restricted flag. This flag alone is not a permissions model.

[Tiers](#tiers) · [Files](#files) · [Inspection](#inspection) · [Development](#development) · [Media](#media) · [Operations](#operations) · [Networking](#networking) · [Python](#python) · [Rubbish](#rubbish) · [System](#system)

## Tiers

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`tier`](../../source/build%20software/brick/brick.py#L14645) | `t` | `tier` | Yes | — |
| [`change tier`](../../source/build%20software/brick/brick.py#L15079) | `ct` | `change tier <tier>`<br>`change tier back` | Yes | — |
| [`open tier`](../../source/build%20software/brick/brick.py#L15179) | `ot` | `open tier <tier>` | Yes | — |
| [`open tiers`](../../source/build%20software/brick/brick.py#L15749) | `ots` | `open tiers <tier>`<br>`open tiers <tier> up to <count> levels` | Yes | — |
| [`expose tier`](../../source/build%20software/brick/brick.py#L15416) | `et` | `expose tier <tier>` | Yes | — |
| [`expose tiers`](../../source/build%20software/brick/brick.py#L15867) | `ets` | `expose tiers <tier>`<br>`expose tiers <tier> up to <count> levels` | Yes | — |
| [`create tier`](../../source/build%20software/brick/brick.py#L15983) | `crt` | `create tier <name>` | Yes | Yes |
| [`delete tier`](../../source/build%20software/brick/brick.py#L16036) | `dt` | `delete tier <tier or wildcard>` | Yes | Yes |
| [`destroy tier`](../../source/build%20software/brick/brick.py#L16149) | `dst` | `destroy tier <tier or wildcard>` | Yes | Yes |
| [`rename tier`](../../source/build%20software/brick/brick.py#L16449) | `rt` | `rename tier <old> <new>`<br>`rename tier <old> to <new>` | Yes | Yes |
| [`move tier`](../../source/build%20software/brick/brick.py#L16537) | `mvt` | `move tier <source> <destination>`<br>`move tier <source> to <destination>` | Yes | Yes |
| [`copy tier`](../../source/build%20software/brick/brick.py#L16674) | `cpt` | `copy tier <source>`<br>`copy tier <source> <destination>`<br>`copy tier <source> to <destination>` | Yes | — |
| [`reveal`](../../source/build%20software/brick/brick.py#L13806) | — | `reveal` | Yes | — |

## Files

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`create`](../../source/build%20software/brick/brick.py#L13828) | `cr` | `create <file>` | Yes | Yes |
| [`delete`](../../source/build%20software/brick/brick.py#L13879) | `de` | `delete <file or wildcard>` | Yes | Yes |
| [`destroy`](../../source/build%20software/brick/brick.py#L13981) | `ds` | `destroy <file or wildcard>` | Yes | Yes |
| [`rename`](../../source/build%20software/brick/brick.py#L14244) | `re` | `rename <old> <new>`<br>`rename <old> to <new>` | Yes | Yes |
| [`move`](../../source/build%20software/brick/brick.py#L14340) | `mo` | `move <source> <destination>`<br>`move <source> to <destination>` | Yes | Yes |
| [`copy`](../../source/build%20software/brick/brick.py#L14452) | `co` | `copy <source>`<br>`copy <source> <destination>`<br>`copy <source> to <destination>` | Yes | — |
| [`write`](../../source/build%20software/brick/brick.py#L16856) | — | `write <file>` | GUI | — |
| [`write in`](../../source/build%20software/brick/brick.py#L16904) | `wi` | `write in "text" <file>` | Yes | — |
| [`read`](../../source/build%20software/brick/brick.py#L17045) | — | `read <file>`<br>`read <file> from <first> to <last>`<br>`read last <count> from <file>`<br>`read <file> with numbers` | No stdin in JSONL | — |
| [`replace`](../../source/build%20software/brick/brick.py#L19941) | — | `replace "old" "new" <file>`<br>`replace "old" with "new" in <file>`<br>`replace all "old" "new" <file>`<br>`replace all "old" with "new" in <file>` | Yes | — |

## Inspection

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`search`](../../source/build%20software/brick/brick.py#L17071) | `s` | `search <name> [scope tiers]`<br>`search <text> in <file or tier>`<br>`search <names\|files\|tiers> <name> in <tier>`<br>`search <exact\|all> <terms> in <file or tier>` | Yes | — |
| [`show details`](../../source/build%20software/brick/brick.py#L19747) | — | `show details <file or tier>` | Yes | — |
| [`compare`](../../source/build%20software/brick/brick.py#L19842) | — | `compare <path> <path>`<br>`compare <path> with <path>` | Yes | — |

## Development

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`check syntax`](../../source/build%20software/brick/brick.py#L20166) | — | `check syntax <file or tier>` | Tier defect | — |
| [`test`](../../source/build%20software/brick/brick.py#L20428) | — | `test <component>` | Yes | — |

## Media

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`play`](../../source/build%20software/brick/brick.py#L17460) | — | `play <media file>` | GUI | — |
| [`view`](../../source/build%20software/brick/brick.py#L17405) | — | `view <image file>` | GUI | — |

## Operations

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`run`](../../source/build%20software/brick/brick.py#L17641) | `r` | `run <software> [arguments]`<br>`run <software> [arguments] behind` | Behind only · launch failed in study | — |
| [`list software`](../../source/build%20software/brick/brick.py#L17914) | `lsw` | `list software` | Yes | — |
| [`software details`](../../source/build%20software/brick/brick.py#L17940) | `sd` | `software details <software>` | Yes | — |
| [`kill`](../../source/build%20software/brick/brick.py#L18133) | `ko` | `kill <pid\|name\|%order>`<br>`kill <target> force` | Yes | Yes |
| [`list operations`](../../source/build%20software/brick/brick.py#L18067) | `lo` | `list operations [name\|front\|behind\|completed]` | Yes | — |
| [`operation details`](../../source/build%20software/brick/brick.py#L17979) | `od` | `operation details <target>` | Yes | — |
| [`system performance`](../../source/build%20software/brick/brick.py#L18036) | `sp` | `system performance` | Yes | — |
| [`session operations`](../../source/build%20software/brick/brick.py#L18417) | `sops` | `session operations` | Yes | — |
| [`startup operations`](../../source/build%20software/brick/brick.py#L18323) | `suo` | `startup operations` | Yes | — |
| [`add startup operation`](../../source/build%20software/brick/brick.py#L18361) | `aso` | `add startup operation <software> <front or behind>` | Yes | Yes |
| [`remove startup operation`](../../source/build%20software/brick/brick.py#L18380) | `rso` | `remove startup operation <software>` | Yes | Yes |
| [`change startup operation`](../../source/build%20software/brick/brick.py#L18398) | `cso` | `change startup operation <software> <front or behind>` | Yes | Yes |
| [`read log`](../../source/build%20software/brick/brick.py#L18215) | — | `read log <pid\|name\|%order>` | Yes | — |
| [`follow log`](../../source/build%20software/brick/brick.py#L18233) | — | `follow log <pid\|name\|%order>` | Blocked in JSONL | — |
| [`wait for`](../../source/build%20software/brick/brick.py#L18252) | — | `wait for <pid\|name\|%order>` | Blocked in JSONL · one-shot defect | — |

## Networking

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`network`](../../source/build%20software/brick/brick.py#L18960) | — | `network` | Yes | — |
| [`network details`](../../source/build%20software/brick/brick.py#L18652) | `nd` | `network details` | Yes | — |
| [`list network interfaces`](../../source/build%20software/brick/brick.py#L18679) | `lni` | `list network interfaces` | Yes | — |
| [`use network interface`](../../source/build%20software/brick/brick.py#L18702) | `uni` | `use network interface automatic`<br>`use network interface <interface>` | Yes | Yes |
| [`set network address`](../../source/build%20software/brick/brick.py#L18732) | `sna` | `set network address automatic`<br>`set network address <address> <prefix> <gateway>` | Yes | Yes |
| [`dns status`](../../source/build%20software/brick/brick.py#L18809) | `dns` | `dns status` | Yes | — |
| [`set dns automatic`](../../source/build%20software/brick/brick.py#L18827) | `sda` | `set dns automatic` | Yes | Yes |
| [`set dns servers`](../../source/build%20software/brick/brick.py#L18845) | `sds` | `set dns servers <primary>`<br>`set dns servers <primary> <secondary>` | Yes | Yes |
| [`firewall status`](../../source/build%20software/brick/brick.py#L18872) | `fws` | `firewall status` | Yes | — |
| [`set firewall`](../../source/build%20software/brick/brick.py#L18893) | `sfw` | `set firewall protected`<br>`set firewall open` | Yes | Yes |
| [`scan wifi`](../../source/build%20software/brick/brick.py#L18910) | `sw` | `scan wifi` | Yes | — |
| [`list wifi networks`](../../source/build%20software/brick/brick.py#L18927) | `lwn` | `list wifi networks` | Yes | — |
| [`ping`](../../source/build%20software/brick/brick.py#L19276) | — | `ping <host>` | Yes | — |
| [`receive`](../../source/build%20software/brick/brick.py#L19358) | — | `receive <page>` | Yes | — |

## Python

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`python status`](../../source/build%20software/brick/brick.py#L20534) | `ps` | `python status` | Yes | — |
| [`check python`](../../source/build%20software/brick/brick.py#L20696) | `cp`, `cpm` | `check python` | Yes | — |
| [`python history`](../../source/build%20software/brick/brick.py#L20719) | `ph` | `python history` | Yes | — |
| [`list python modules`](../../source/build%20software/brick/brick.py#L20569) | `lpm` | `list python modules` | Yes | — |
| [`show python module`](../../source/build%20software/brick/brick.py#L20608) | `spm` | `show python module <name>` | Yes | — |
| [`find python module`](../../source/build%20software/brick/brick.py#L20640) | `fpm` | `find python module <name>` | Yes | — |
| [`list python updates`](../../source/build%20software/brick/brick.py#L20666) | `lpu` | `list python updates` | Yes | — |
| [`install python module`](../../source/build%20software/brick/brick.py#L20754) | `ipm` | `install python module <name>`<br>`install python module <name> version <version>` | Yes | Yes |
| [`install python wheel`](../../source/build%20software/brick/brick.py#L20798) | `ipw` | `install python wheel <file>` | Yes | Yes |
| [`remove python module`](../../source/build%20software/brick/brick.py#L20837) | `rpm` | `remove python module <name>` | Yes | Yes |
| [`update python module`](../../source/build%20software/brick/brick.py#L20841) | `upm` | `update python module <name>` | Yes | Yes |
| [`update python modules`](../../source/build%20software/brick/brick.py#L20862) | `upms` | `update python modules` | Yes | Yes |
| [`pin python module`](../../source/build%20software/brick/brick.py#L20845) | `ppm` | `pin python module <name>` | Yes | Yes |
| [`unpin python module`](../../source/build%20software/brick/brick.py#L20849) | `unpm` | `unpin python module <name>` | Yes | Yes |
| [`repair python modules`](../../source/build%20software/brick/brick.py#L20866) | `rprm` | `repair python modules` | Yes | Yes |
| [`restore python modules`](../../source/build%20software/brick/brick.py#L20870) | `rspm` | `restore python modules` | Yes | Yes |
| [`export python lock`](../../source/build%20software/brick/brick.py#L20946) | `epl` | `export python lock <file>` | Yes | — |
| [`apply python lock`](../../source/build%20software/brick/brick.py#L20977) | `apl` | `apply python lock <file>` | Yes | Yes |

## Rubbish

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`list rubbish`](../../source/build%20software/brick/brick.py#L19444) | `lr` | `list rubbish` | Yes | — |
| [`rubbish details`](../../source/build%20software/brick/brick.py#L19473) | `rd` | `rubbish details <id>` | Yes | — |
| [`empty`](../../source/build%20software/brick/brick.py#L19509) | — | `empty` | From rubbish | — |
| [`restore`](../../source/build%20software/brick/brick.py#L19563) | — | `restore <name>`<br>`restore <name> from <original tier>`<br>`restore id <id>` | From rubbish | — |

## System

| Directive | Aliases | Registered forms | Mode | Restricted |
|---|---|---|---|---|
| [`check system`](../../source/build%20software/brick/brick.py#L20364) | — | `check system` | Yes | — |
| [`list drives`](../../source/build%20software/brick/brick.py#L3321) | `ld` | `list drives` | Yes | — |
| [`drive details`](../../source/build%20software/brick/brick.py#L3351) | `dd` | `drive details <number>` | Yes | — |
| [`role`](../../source/build%20software/brick/brick.py#L13455) | — | `role` | Yes | — |
| [`architect`](../../source/build%20software/brick/brick.py#L13670) | — | `architect` | GUI | — |
| [`list system drivers`](../../source/build%20software/brick/brick.py#L20273) | `lsd` | `list system drivers` | Yes | — |
| [`system driver details`](../../source/build%20software/brick/brick.py#L20309) | `sdd` | `system driver details <name>` | Yes | — |
| [`time`](../../source/build%20software/brick/brick.py#L13750) | — | `time` | Yes | — |
| [`set timezone`](../../source/build%20software/brick/brick.py#L17199) | `stz` | `set timezone <area/city>` | Yes | Yes |
| [`set automatic time`](../../source/build%20software/brick/brick.py#L17223) | `sat` | `set automatic time <off or internet or virtualbox or both>` | Yes | Yes |
| [`set date and time`](../../source/build%20software/brick/brick.py#L17263) | `sdt` | `set date and time <dd.mm.yae> <hh.mm>` | Yes | Yes |
| [`terminal name`](../../source/build%20software/brick/brick.py#L17299) | `tn` | `terminal name` | Yes | — |
| [`set terminal name`](../../source/build%20software/brick/brick.py#L17310) | `stn` | `set terminal name <name>` | Yes | Yes |
| [`change master name`](../../source/build%20software/brick/brick.py#L17343) | `cmn` | `change master name <name>` | Blocked in JSONL | Yes |
| [`change master password`](../../source/build%20software/brick/brick.py#L17372) | `cmp` | `change master password` | Blocked in JSONL | Yes |
| [`history`](../../source/build%20software/brick/brick.py#L3691) | `h` | `history`<br>`history <count>` | Yes | — |
| [`clear history`](../../source/build%20software/brick/brick.py#L3721) | `ch` | `clear history` | Yes | Yes |
| [`clear`](../../source/build%20software/brick/brick.py#L13735) | `cl` | `clear` | Yes | — |
| [`version`](../../source/build%20software/brick/brick.py#L13443) | `v` | `version` | Yes | — |
| [`help`](../../source/build%20software/brick/brick.py#L13772) | — | `help` | Yes | — |
| [`log out`](../../source/build%20software/brick/brick.py#L13721) | — | `log out` | GUI | — |
| [`shut down`](../../source/build%20software/brick/brick.py#L13687) | — | `shut down` | GUI | — |
| [`restart`](../../source/build%20software/brick/brick.py#L13704) | — | `restart` | GUI | — |
| [`exit`](../../source/build%20software/brick/brick.py#L13675) | — | `exit` | GUI | — |

[Back to the plan](README.md)
