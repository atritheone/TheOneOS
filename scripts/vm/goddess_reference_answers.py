"""Direct answers for documented behavior and exact Brick syntax."""

from pathlib import Path
import re

from GODDESS import pilot


BRICK = 'source/build software/brick/brick.py'
PILOT = 'source/build software/GODDESS/pilot.py'
WORKER = 'scripts/vm/goddess worker.py'
ANGEL = 'source/entry/init/ANGEL.md'
ROOTHEALTH = 'source/entry/roothealth/README.md'
PYTHON = 'source/python/README.md'
BRIDGE = 'source/build software/operations/operationsserver.py'


def fact(root, answer, *anchors):
    citations = []
    for path, marker in anchors:
        try:
            lines = (root / path).read_text(encoding='utf-8-sig').splitlines()
        except OSError:
            return None
        line = next((i for i, text in enumerate(lines,1) if marker in text), None)
        if line is None:
            return None
        citations.append(f'{path}:{line}')
    return {'status':'ok', 'answer':answer, 'citations':citations, 'metrics':{'backend':'release_facts'}}


def brick_fact(root, text):
    if (re.search(r'\b(?:ct|change tier)\s+back\b', text)
            and re.search(r'\b(?:what|how|why|where)\b', text)
            and not re.search(r'\b(?:here|current tier|right now)\b', text)):
        return fact(root, '`ct back` LOOKS FOR A LITERAL CHILD TIER NAMED `back`. IF IT IS MISSING, '
                    'BRICK REPORTS `not_found` AND LEAVES THE CURRENT TIER UNCHANGED. '
                    'USE `return to previous tier` FOR HISTORY.',
                    (BRICK, 'literal child lookup'), (BRICK, 'return to previous tier'))
    if ('matches neither' in text or re.search(r'\b(?:unknown|unrecognized|unrecognised)\s+(?:input|command|directive)\b',text)) and 'directive' in text:
        return fact(root, 'BRICK HANDLES UNKNOWN DIRECTIVES ITSELF. PREFIX A QUESTION WITH `goddess` TO ASK ME.',
                    (BRICK, 'def goddessinput('))
    if '/new' in text and re.search(r'\b(?:conversation|remembered|session|reset|forget)\b',text):
        return fact(root, '`goddess /new` STARTS A FRESH CONVERSATION. BRICK CLEARS THE RECENT CONVERSATION AND THE '
                    'FACTS GODDESS WAS ASKED TO REMEMBER IN THAT SESSION.', (BRICK, "if control in ('/exit', '/new')"))
    if re.search(r'\b(?:how many|maximum|limit)\b',text) and re.search(r'\b(?:facts|remembered facts)\b',text):
        return fact(root, f'I CAN KEEP {pilot.MEMORY_ITEMS} EXPLICITLY REMEMBERED FACTS IN A BRICK SESSION. '
                    'THESE ARE FACTS YOU ASK ME TO REMEMBER.', (PILOT, 'MEMORY_ITEMS ='))
    if 'approval' in text and re.search(r'\b(?:how long|expire|expires|time limit|timeout)\b',text):
        return fact(root, f'A GODDESS DIRECTIVE PROPOSAL IN BRICK CAN BE APPROVED FOR {pilot.TOOL_APPROVAL_SECONDS} '
                    'SECONDS. CHANGING CONTEXT CAN INVALIDATE IT SOONER.', (PILOT, 'TOOL_APPROVAL_SECONDS ='),
                    (BRICK, 'def goddessactionscope('))
    if 'propos' in text and re.search(r'\b(?:decline|cancel|reject)\b', text) and re.search(
            r'\b(?:how|what command|which command)\b', text):
        return fact(root, 'TYPE `/cancel` TO DECLINE A PENDING GODDESS DIRECTIVE IN BRICK.',
                    (BRICK, "if line in ('/approve', '/cancel')"))
    if 'propos' in text and re.search(r'\b(?:completed|already run|effect|finish)\b',text):
        return fact(root, 'NO. A PROPOSAL WAITS FOR YOU TO TYPE `/approve`. I REPORT THE ACTION AFTER BRICK RETURNS '
                    'THE ACTUAL RESULT.', (BRICK, "if line in ('/approve', '/cancel')"), (BRICK, 'def executegoddessaction('))
    if re.search(r'\b(?:arithmetic|calculate|calculator)\b',text) and re.search(r'\b(?:load|loading|q5|model)\b',text):
        return fact(root, 'YES. I USE AN EXACT LOCAL CALCULATOR FOR SUPPORTED ARITHMETIC EXPRESSIONS. I CAN '
                    'RETURN THE VERIFIED RESULT THROUGH BRICK WITHOUT LOADING THE Q5 MODEL.',
                    (WORKER, 'calculation.calculate_request(question)'),
                    ('source/build software/GODDESS/calculation.py', 'def evaluate('))
    if 'headless' in text and 'bridge' in text and re.search(r'\b(?:idle|inactivity|keep|alive|expiry|expire)\b',text):
        source = (root/BRIDGE).read_text(encoding='utf-8-sig')
        seconds = re.search(r'^VMTESTBRICKIDLESECONDS\s*=\s*(\d+)\s*$',source,re.M)
        if seconds:
            return fact(root, f'VALID SUBMISSIONS AND POLLS KEEP THE HEADLESS BRICK SESSION ALIVE IN THE TEST VM. '
                        f'THE BRIDGE CLOSES IT AFTER {seconds[1]} SECONDS OF INACTIVITY.',
                        (BRIDGE, 'VMTESTBRICKIDLESECONDS ='), (BRIDGE, "session['last_used'] = time.monotonic()"),
                        ('scripts/VM TESTING.md', 'valid submissions and polls keep a session alive'))
    if (re.search(r'\bhidden (?:entries|items|files)\b', text) and re.search(r'\btier\b', text)
            and re.search(r'\b(?:list(?:ing)?|reveal(?:ing)?|open|expose)\b', text)):
        return fact(root, '`open tier <tier>` LISTS VISIBLE ITEMS. `expose tier <tier>` LISTS HIDDEN ITEMS AS WELL.',
                    (BRICK, "makespec('open tier',"), (BRICK, "makespec('expose tier',"))
    return None


def recovery_fact(root, text):
    if 'roothealth' in text:
        exit_code = re.search(r'\b(?:exit(?: code)?|return code)\s+`?(\d{1,3})\b', text)
        if exit_code and not re.search(r'\b(?:compare|difference|versus|vs)\b', text):
            source = (root / ROOTHEALTH).read_text(encoding='utf-8-sig')
            table = source.partition('The stable exits are:')[2].partition('Only exit')[0]
            definition = re.search(rf'^\|\s*`?{exit_code[1]}`?\s*\|\s*(.+?)\s*\|$', table, re.M)
            if definition:
                return fact(root, f'ROOTHEALTH EXIT `{exit_code[1]}` MEANS {definition[1].upper()}.',
                            (ROOTHEALTH, definition[0]))
        if re.search(r'\b(?:nonzero|non-zero|non zero)\b',text) and re.search(r'\b(?:mount|admission|boot)\b',text):
            return fact(root, 'A NONZERO ROOTHEALTH BOOT RESULT REFUSES HARDWARE ROOT ADMISSION. ANGEL DOES NOT '
                        'MOUNT THE ROOT DRIVE THROUGH THE NORMAL BOOT PATH. SHE PRESERVES THE DIAGNOSTIC EVIDENCE.',
                        (ANGEL,'A nonzero result is an admission'), (ROOTHEALTH,'Only exit `0` permits boot.'))
        if 'nonredundant' in text and 'journal' in text:
            return fact(root, 'THE JOURNAL RECORDS VERIFIED BEFORE IMAGES AND TRANSACTION STATE FOR NONREDUNDANT '
                        'METADATA CHANGES. AFTER AN INTERRUPTION, ROOTHEALTH CAN ROLL BACK OR FINISH THE TRANSACTION.',
                        (ROOTHEALTH,'All nonredundant metadata changes'))
        if 'dirty flag' in text and re.search(r'\b(?:when|clear|after)\b',text):
            return fact(root, 'ROOTHEALTH CLEARS THE NTFS DIRTY FLAG AFTER A FRESH POST-REPAIR CHECK PASSES. '
                        'CLEARING THE FLAG IS A SEPARATE JOURNAL TRANSACTION, FOLLOWED BY ANOTHER FRESH RESCAN.',
                        (ROOTHEALTH,'dirty flag remains set until a fresh process'))
        if re.search(r'\b(?:peers?|mirrors?|copies)\b',text) and re.search(r'\b(?:conflict|conflicting|disagree)\b',text):
            return fact(root, 'CONFLICTING VALID PEERS DO NOT AUTHORIZE ROOTHEALTH TO OVERWRITE EITHER COPY. '
                        'IT REFUSES A REPAIR BASED SOLELY ON THAT CONFLICT.', (ROOTHEALTH,'conflicting valid peers are'))
        if re.search(r'\b(?:comprehensive|offline)\b', text) and re.search(r'\b(?:boot|boot-repair)\b', text):
            return fact(root, 'YES. ANGEL USES THE BOUNDED `--boot-repair` MODE FOR BOOT. THE COMPREHENSIVE '
                        '`--check` AND `--repair` MODES ARE AVAILABLE FOR ENGINEERING AND OFFLINE RECOVERY.',
                        (ROOTHEALTH, 'Angel uses only the bounded boot mode'), (ROOTHEALTH, 'Engineering and offline recovery retain'))
    if (('angel' in text or 'boot' in text) and 'goddess' in text and re.search(r'\bpid\s*1\b', text) or
            'angel' in text and re.search(r'\b(?:handing control|hand over control|handoff)\b', text)
            and re.search(r'\b(?:boot|root|desktop)\b', text)):
        return fact(root, 'ANGEL CONTROLS BOOT, PREPARES AND VERIFIES THE ROOT DRIVE, THEN HANDS CONTROL TO GODDESS. '
                    'GODDESS BECOMES PID 1 AFTER THAT HANDOFF.', (ANGEL,'becomes PID 1 only after Angel'))
    if ('angel' in text or 'recovery' in text) and re.search(r'\bpython\b',text) and re.search(r'\b(?:differences?|changes?|damage)\b',text):
        if re.search(r'\b(?:python-only|solely|only|exclusively)\b',text) and not re.search(
                r'\b(?:refus\w*|wrong-root|unidentified|unavailable|nonzero)\b',text):
            return fact(root, 'WHEN THE VERIFIED RECOVERY COMPARISON FINDS A PYTHON-ONLY DIFFERENCE, ANGEL '
                        'RECOMMENDS THE PYTHON REPAIR ACTION. IT RETAINS USER FILES AND SETTINGS.',
                        (ANGEL,'A Python-only difference recommends Python repair'), (ANGEL,'Python and build repair retain'))
    return None


def python_coroutine_answer(text):
    if (not re.match(r'^(?:what (?:happens|does)|why)\b', text) or 'python' not in text or 'generator' in text
            or not re.search(r'\b(?:async|asynchronous|coroutine)\b', text)
            or not re.search(r'\bcall(?:ed|ing|s)?\b', text)
            or not re.search(r'\bwithout (?:using )?`?await(?:ing)?\b', text)):
        return None
    return {
        'status': 'ok',
        'answer': 'THE CALL RETURNS A COROUTINE OBJECT. THE FUNCTION BODY DOES NOT RUN AT THAT POINT. '
                  'USE `await` TO RUN THE COROUTINE IN THE CURRENT TASK, OR `asyncio.create_task()` '
                  'TO SCHEDULE IT ON A RUNNING EVENT LOOP.',
        'citations': ['https://docs.python.org/3.14/library/asyncio-task.html#coroutines'],
        'metrics': {'backend': 'release_facts'},
    }


def release_answer(root: Path, question):
    text = question.casefold().strip()
    if answer := python_coroutine_answer(text):
        return answer
    if re.search(r'\b(?:t1os|the one os)\b', text) and re.search(r'\bpython (?:package|module) manager\b', text):
        if (('protocol' in text and re.search(r'\bwhich\b.+\b(?:interfaces|apps|clients)\b', text))
                or ('socket' in text and re.search(r'\b(?:where|path)\b', text))):
            source = (root / PYTHON).read_text(encoding='utf-8-sig')
            socket = re.search(r'JSON protocol over `([^`]+)`', source)
            if socket:
                return fact(root, f'BRICK AND SETTINGS SHARE A NEWLINE-DELIMITED JSON PROTOCOL OVER `{socket[1]}`.',
                            (PYTHON, socket[0]))
        if 'site-packages' in text and 'generation' in text:
            return fact(root, 'THE MANAGER INSTALLS MODULES DIRECTLY IN THE ORDINARY `site-packages` DIRECTORY.',
                        (PYTHON, 'separate generation directory'))
    if re.search(r'\b(?:t1os|the one os)\b',text) and 'python' in text and 'path' in text and re.search(
            r'\b(?:canonical|stable)\b',text) and re.search(r'\b(?:interpreter|entrypoint)\b',text):
        source=(root/PYTHON).read_text(encoding='utf-8-sig')
        path=re.search(r'The stable T1OS interpreter path is:\s*```\w*\s*([^\n]+)',source)
        if path:
            return fact(root,f'THE STABLE T1OS PYTHON INTERPRETER PATH IS `{path[1].strip()}`.',
                        (PYTHON,'The stable T1OS interpreter path is:'))
    if not re.search(r'\b(?:what|when|which|who|why|how|can|does|is|are)\b',text):
        return None
    if re.search(r'\b(?:the one os|t1os)\b', text):
        if (re.search(r'\b(?:role|purpose|what does|who is)\b', text) and
                re.search(r'\bangel\b', text) and re.search(r'\bboot(?:ing)?\b', text) and
                not re.search(r'\b(?:fail\w*|error|pid|repair|roothealth|reset|reinstall|why|when|how)\b', text)):
            return fact(root, 'ANGEL GUARDS THE BOOT PARTITION AND MANAGES RECOVERY. SHE PREPARES AND VERIFIES '
                        'THE ROOT DRIVE BEFORE HANDING CONTROL TO GODDESS.',
                        (ANGEL, 'Angel is the guardian'), (ANGEL, 'prepared and verified the root drive'))
        if (re.search(r'\b(?:which|what)\s+(?:app|component|program)\b', text) and 'file explorer' in text and
                'expanse' in text and re.search(r'\b(?:provide|do|role|purpose)\b', text) and
                not re.search(r'\b(?:launch|run|start|close|open|why|how)\b', text)):
            return fact(root, 'ARRAY IS THE FILE EXPLORER. EXPANSE PROVIDES THE DESKTOP AND TASKBAR.',
                        ('source/build software/array/array.py', 'array is the file explorer'),
                        ('source/build software/expanse/expanse.py', 'expanse is the desktop and taskbar'))
    if 'brick' in text:
        result=brick_fact(root,text)
        if result:
            return result
    if re.search(r'\b(?:t1os|the one os|roothealth|angel)\b',text):
        return recovery_fact(root,text)
    return None
