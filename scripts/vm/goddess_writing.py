"""Keep explicit writing and answer constraints through generation."""

from dataclasses import dataclass
import re


HEADINGS = re.compile(
    r'\b(?:headings|section titles)(?:\s+in order)?\s*(?::|\bare\b)\s*([^.!?;\n]{3,240})', re.I,
)
ENDING = re.compile(r'\bend (?:the (?:guide|answer) )?(?:on (?:a separate|its own) line )?with\s+([^.!?;\n]{2,80})', re.I)
LABEL = re.compile(r"[\w][\w &'’()/+–—:-]{0,49}\Z")
DECORATION = re.compile(r'^(?:#{1,6}\s+|\d+[.)]\s+|[-•]\s+)')
ASSISTANT_INTRO = re.compile(r"(?:^[ \t]*|(?<=[.!?])\s+)i(?: am|['’]m) goddess\b[^.!?\n]*[.!?]?\s*", re.I | re.M)
WORDS = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*")
TOKEN_STOPS = {'limit', 'length'}
NAME = r"[A-Z][^\W\d_]*(?:[-'’][A-Z][^\W\d_]*)?"
NAMED_PERSON = re.compile(rf'(?i:\bnamed\s+)({NAME}(?: +{NAME}){{0,2}})')
RECIPIENT = re.compile(
    rf'(?i:\b(?:email|message|reply|reminder|memo|note|letter|apology|confirmation|invitation)\b[^.!?\n]{{0,24}}?'
    rf'\b(?:to|for)\s+)({NAME}(?: +{NAME}){{0,2}})'
    rf'(?!,\s+{NAME})(?=\s+(?i:about|for|regarding|to|on|asking|confirming|saying|telling)\b|[,.!?]|$)',
)
TRANSFORM = re.compile(
    r'^(?:(?:can|could|would) you\s+)?(?:please\s+)?'
    r'(rewrite|summari[sz]e|translate|proofread|compress|condense|shorten)\b([^:\n]{0,140}):\s*(.+)\Z',
    re.I | re.S,
)
NUMBER_WORDS = ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve')
NUMERAL = re.compile(r'(?<![\w\d])(?:\d+(?:[.,]\d+)*|' + '|'.join(NUMBER_WORDS) + r')(?![\w\d])', re.I)
COUNTED_POINTS = re.compile(
    r'\b(?:give|find|list|name|provide|tell me)\s+(?:me\s+)?(two|three|four|five|six|[2-6])\s+'
    r'(?:[\w-]+\s+){0,2}(?:things|ways|points|reasons|examples|benefits|drawbacks|uses|similarities|differences)\b', re.I,
)
OMIT_ADDRESS = re.compile(
    r'\b(?:(?:no|without|omit|skip) (?:a |any |the )?(?:greeting|salutation|names?|addressee)'
    r'|(?:do not|don[’\']t|never) (?:greet|address|name|mention))\b', re.I,
)
COMPARISON_SENTENCE = re.compile(r'\b(?:one|a single|1) sentence\b', re.I)
SENTENCE_INSTRUCTION = re.compile(
    r'(?:[.!?]\s+(?:answer|reply|respond|explain|write it)\s+)?\s+in (?:one|a single|1) sentence\b', re.I,
)
COMPARISON_COUNT = re.compile(
    r'\b(two|three|[23]) (?:distinct |different )?(?:similarities|differences) between\b'
    r'|\b(two|three|[23]) (?:distinct |different )?ways\b[^.!?\n]{0,95}\bdiffer\b'
    r'|\bcompare\b[^.!?\n]{1,110}\bin (two|three|[23]) (?:distinct |different )?ways\b', re.I,
)
RECIPIENT_REQUEST = re.compile(
    r'(?:^|[.!?]\s+)ask for (?P<item>[^.?!\n]{3,180}?)'
    r'(?=[.?!]|$|(?:,\s*|\s+)and (?:say|tell|mention|include|add|note|explain|clarify)\b)', re.I,
)


def recipient_request(question, recipient):
    """Clarify an implicit request within a draft addressed to one person."""
    if not recipient or not (match := RECIPIENT_REQUEST.search(question)):
        return None
    return f'Please provide {match["item"]}.'


def comparison_count(question):
    if not COMPARISON_SENTENCE.search(question) or not (match := COMPARISON_COUNT.search(question)):
        return 0
    count = next(value.lower() for value in match.groups() if value)
    return NUMBER_WORDS.index(count) if count in NUMBER_WORDS else int(count)


def short_comparison(generate, turns, budget, count):
    draft_turns = [dict(turn) for turn in turns]
    draft_turns[0]['content'] = ('ANSWER WITH A SHORT NUMBERED LIST IN NATURAL UPPERCASE. '
                                 'EACH ITEM MUST BE A COMPLETE COMPARISON OF BOTH SUBJECTS. '
                                 'COVER A DIFFERENT ASPECT IN EACH ITEM. GIVE THE LIST DIRECTLY.')
    aspects = ('Use the first item for the main purpose, behavior, or kind of information. Use the second for '
               'a concrete feature separate from purpose, such as the objects’ parts, layout, controls, or materials. '
               'Choose suitable aspects for the subjects. Avoid claims that are true only of a subtype unless you name it.')
    if re.search(r'\bsimilarities\b', turns[-1]['content'], re.I):
        aspects += (' If both subjects are physical objects, name a part both typically have that a person can point to, '
                    'such as a handle, switch, or hinge when it fits.')
    if count == 3:
        aspects += ' Use the third item for a separate constraint or condition.'
    draft_turns[-1]['content'] = (
        SENTENCE_INSTRUCTION.sub('', draft_turns[-1]['content']).strip()
        + f'\n\nGive exactly {count} numbered items on separate lines, one complete comparison per item. '
        + aspects
    )
    draft = generate(draft_turns, budget)
    lines = [line.strip() for line in draft['content'].splitlines() if line.strip()]
    numbered = [match for line in lines if (match := re.fullmatch(r'([1-9]\d?)[.)]\s+(.+)', line))]
    if [int(match[1]) for match in numbered] == list(range(1, count + 1)):
        lines = [match[2] for match in numbered]
    clauses = [re.sub(r'^[a-z]+(?: [a-z]+){0,3}:\s+', '', DECORATION.sub('', line), flags=re.I).removesuffix('.')
               for line in lines]
    if (draft.get('stop_type') in TOKEN_STOPS or len(clauses) != count or
            len({clause.casefold() for clause in clauses}) != count or
            any(count_words(clause) < 4 or re.search(r'[!?]|\.\s', clause) for clause in clauses)):
        return None
    return dict(draft, content=', and '.join(clauses) + '.')


def includes_detail(answer, detail):
    return re.search(r'(?<!\w)' + re.escape(detail) + r'(?!\w)', answer, re.I) is not None


def explicit_constraints(question, *, writing, transform):
    instructions = []
    required = []
    recipient = None
    if writing:
        recipients = tuple(dict.fromkeys(match[1] for match in RECIPIENT.finditer(question)))
        if len(recipients) == 1 and not OMIT_ADDRESS.search(question):
            recipient = recipients[0]
            instructions.append(f'ADDRESS THE MESSAGE TO {recipient} BY NAME. '
                                'WHEN ASKING THE RECIPIENT TO DO SOMETHING, ASK THEM DIRECTLY.')
        names = tuple(dict.fromkeys(match[1] for match in NAMED_PERSON.finditer(question)))
        if names:
            instructions.append('USE THESE NAMES IN THE TEXT ITSELF: ' + ', '.join(names) + '.')
            required.extend((name, (name,)) for name in names)
    if transform and transform[1].lower() in ('compress', 'condense', 'shorten'):
        qualifier = transform[2]
        if re.search(r'\b(?:preserve|keep|retain)\b[^.]{0,55}\b(?:counts?|numbers?|quantities)\b', qualifier, re.I):
            for count in dict.fromkeys(value.lower() for value in NUMERAL.findall(transform[3])):
                alternatives = (count,)
                if count in NUMBER_WORDS:
                    alternatives += (str(NUMBER_WORDS.index(count)),)
                elif count.isascii() and count.isdecimal() and len(count) <= 2 and int(count) < len(NUMBER_WORDS):
                    alternatives += (NUMBER_WORDS[int(count)],)
                required.append((count, alternatives))
            instructions.append('KEEP EVERY COUNT ATTACHED TO THE THING IT MEASURES.')
        elif re.search(r'\b(?:one|single) sentence\b', qualifier, re.I):
            instructions.append('FIT THE SUPPLIED FACTS, QUANTITIES, AND WHAT HAPPENED TO EACH GROUP INTO ONE SENTENCE.')
    if not writing and not transform:
        if match := COUNTED_POINTS.search(question):
            instructions.append(f'INCLUDE {match[1].upper()} POINTS FOR THE COUNTED PART OF THE REQUEST. '
                                'EACH POINT MUST ADD A DIFFERENT IDEA. '
                                'IF THE USER ASKS FOR ONE SENTENCE, JOIN THE POINTS IN THAT SENTENCE. '
                                'WHEN GIVING ADVICE, ADDRESS THE READER DIRECTLY.')
            if match[0].lower().endswith(('differences', 'similarities')):
                instructions.append('COMPARE BOTH SUBJECTS ON A SEPARATE ASPECT IN EACH POINT.')
            if match[0].lower().endswith('similarities'):
                instructions.append('IF BOTH SUBJECTS ARE PHYSICAL OBJECTS, INCLUDE A SHARED VISIBLE PART OR FEATURE. '
                                    'THE PHYSICAL FEATURE MUST BE INDEPENDENT OF WHAT PEOPLE USE THEM FOR.')
            if match[0].lower().endswith(('benefits', 'drawbacks')):
                instructions.append('USE A DIFFERENT PRACTICAL OUTCOME FOR EACH POINT. '
                                    'A FEATURE AND ITS IMMEDIATE EFFECT COUNT AS ONE POINT.')
        if re.search(r'\b(?:label (?:each|every|the|all)|labels? for (?:each|every))\b[^.!?\n]{0,30}'
                     r'\b(?:points?|items?|benefits?|drawbacks?)\b', question, re.I):
            instructions.append('LABEL EACH INDIVIDUAL POINT SEPARATELY, INCLUDING POINTS OF THE SAME TYPE.')
        if re.search(r'\bwhy\b', question, re.I):
            instructions.append('STATE THE SPECIFIC CAUSE OR MECHANISM. INCLUDE ANY EXAMPLE OR OTHER PART REQUESTED.')
            if re.search(r'\b(?:faster|slower|more quickly|more slowly)\b', question, re.I):
                instructions.append('FOR THE RATE COMPARISON, NAME THE FACTOR THAT CHANGES AND EXPLAIN HOW IT '
                                    'CHANGES THE RATE OF THE PROCESS. DESCRIBE WHAT HAPPENS TO THE THING ITSELF.')
                if re.search(r'\b(?:breeze|wind|airflow|moving air)\b', question, re.I):
                    instructions.append('IF AIR CARRIES SOMETHING AWAY, EXPLAIN HOW THAT CHANGES ITS '
                                        'CONCENTRATION NEAR THE SOURCE OR ITS EXCHANGE WITH THE SURROUNDINGS.')
        if re.search(r'\b(?:does (?:it|that|this) (?:automatically|necessarily|follow|mean)|must (?:it|that|this) also)\b',
                     question, re.I):
            instructions.append('STATE THE EXACT CONCLUSION THAT FOLLOWS OR DOES NOT FOLLOW. '
                                'USE THE SAME ENTITIES, ORDER, AND DIRECTION AS THE QUESTION.')
    return instructions, required, recipient


def retry_missing_details(response, generate, turns, budget, required):
    def missing(answer):
        return [label for label, alternatives in required if not any(
            includes_detail(answer, value) for value in alternatives
        )]

    omitted = missing(response['content'])
    if not omitted:
        return response, False
    retry_turns = [dict(turn) for turn in turns]
    retry_turns[-1]['content'] += (
        '\n\nInclude these required details explicitly in the result: '
        + ', '.join(omitted) + '. KEEP THE REQUESTED FORMAT.'
    )
    retry = generate(retry_turns, budget)
    if retry.get('stop_type') not in TOKEN_STOPS and not missing(retry['content']):
        return retry, True
    return response, True


def label_key(line):
    line = DECORATION.sub('', line.strip()).strip(' `*_:#.').casefold()
    return line


def count_words(text):
    return len(WORDS.findall(text))


def without_intro(text):
    opening, separator, remainder = text.partition('\n\n')
    opening = ASSISTANT_INTRO.sub(' ', opening).strip()
    return (opening + separator + remainder).lstrip()


@dataclass(frozen=True)
class Guide:
    headings: tuple[str, ...]
    ending: str | None = None

    @classmethod
    def from_question(cls, question):
        match = HEADINGS.search(question)
        if match is None:
            if (re.search(r'\bguide\b', question, re.I) and
                    re.search(r'\b(?:use|with|in) (?:three|3) sections\b', question, re.I)):
                marker = ENDING.search(question)
                return cls(('GETTING STARTED', 'PUTTING THE PLAN INTO PRACTICE', 'FOLLOWING UP'),
                           marker[1].strip(' *"') if marker else None)
            return None
        text = match[1]
        separators = r',\s*(?:and\s+)?' if ',' in text else r'\s+and\s+'
        headings = tuple(part.strip(' `"*') for part in re.split(separators, text, flags=re.I))
        if (not 2 <= len(headings) <= 8 or any(not LABEL.fullmatch(title) for title in headings) or
                len({title.casefold() for title in headings}) != len(headings)):
            return None
        marker = ENDING.search(question)
        ending = marker[1].strip(' `"*') if marker else None
        return cls(headings, ending)

    def canonical(self, line):
        key = label_key(line)
        for title in self.headings:
            if key in {title.casefold(), 'the ' + title.casefold()}:
                return title
        if self.ending and key == label_key(self.ending):
            return self.ending
        return None

    def normalize(self, answer):
        answer = without_intro(answer)
        return '\n'.join(self.canonical(line) or line for line in answer.splitlines())

    def complete(self, answer):
        lines = [line.strip() for line in answer.splitlines() if line.strip()]
        seen = [line for line in lines if line in self.headings]
        sections = self.sections(answer)
        return (seen == list(self.headings) and all(count_words(body) for body in sections.values())
                and (self.ending is None or lines[-1] == self.ending and lines.count(self.ending) == 1))

    def sections(self, answer):
        bodies = {}
        duplicates = set()
        title = None
        for line in answer.splitlines():
            label = line.strip()
            if label == self.ending:
                title = None
            elif label in self.headings:
                title = label
                if title in bodies:
                    duplicates.add(title)
                else:
                    bodies[title] = []
            elif title is not None:
                bodies[title].append(line)
        return {title: '\n'.join(lines).strip() for title, lines in bodies.items() if title not in duplicates}

    def recover(self, generate, turns, words, previous):
        per_section = max(55, round(words / len(self.headings)))
        truncated = previous.get('stop_type') in TOKEN_STOPS
        bodies = {} if truncated else self.sections(previous['content'])
        lengths = {title: count_words(bodies.get(title, '')) for title in self.headings}
        outputs = [previous]
        for title in sorted(self.headings, key=lengths.get):
            if lengths[title] >= per_section * .72 and sum(lengths.values()) >= words * .75:
                break
            # The shell assembles headings and the final marker. Give the model
            # only this section's task so it cannot accidentally write the whole
            # guide again while trying to repair a missing section.
            assignment = turns[-1]['content'].split('\nHeadings in order:', 1)[0]
            assignment = ENDING.sub('', HEADINGS.sub('', assignment))
            assignment = re.sub(r'\b[\d,]+[- ]word(s)?\b', '', assignment, flags=re.I)
            messages = [{'role': 'system', 'content': 'Write clear practical prose in plain text.'},
                        {'role': 'user', 'content': f'Assignment: {assignment}\nWrite only the body of {title}. '
                         f'Write three paragraphs of about {per_section // 3} words each. '
                         'Include a concrete example relevant to this section. No title, headings or closing notes.'}]
            reply = generate(messages, min(1950, per_section * 3 + 140))
            outputs.append(reply)
            lines = without_intro(reply['content'].strip()).splitlines()
            if lines and self.canonical(lines[0]) == title:
                lines.pop(0)
            if self.ending and lines and self.canonical(lines[-1]) == self.ending:
                lines.pop()
            revised = '\n'.join(lines).strip()
            revised_words = count_words(revised)
            if (reply.get('stop_type') not in TOKEN_STOPS and not any(self.canonical(line) for line in lines)
                    and revised_words > lengths[title]):
                bodies[title], lengths[title] = revised, revised_words
            if lengths[title] < per_section * .72:
                # Rebuild a short section from independent, bounded paragraphs.
                paragraphs = []
                for focus in ('Explain the main point', 'Give a concrete worked example', 'Describe one practical pitfall and how to avoid it'):
                    part = generate([{'role': 'system', 'content': 'Write one paragraph in plain prose, without a title.'},
                                     {'role': 'user', 'content': f'{assignment}\nSection: {title}.\n{focus} '
                                      f'in about {per_section // 3} words. Focus only on {title}.'}],
                                    per_section + 90)
                    outputs.append(part)
                    paragraph = without_intro(part['content'].strip())
                    if (part.get('stop_type') not in TOKEN_STOPS and paragraph and paragraph not in paragraphs
                            and not any(self.canonical(line) for line in paragraph.splitlines())):
                        paragraphs.append(paragraph)
                revised = '\n\n'.join(paragraphs)
                if count_words(revised) > lengths[title]:
                    bodies[title], lengths[title] = revised, count_words(revised)
            if lengths[title] < per_section * .55:
                return None
        sections = [part for title in self.headings for part in (title, bodies[title])]
        if self.ending:
            sections.append(self.ending)
        timings = {}
        for key in ('predicted_n', 'predicted_ms', 'prompt_n', 'prompt_ms', 'draft_n', 'draft_n_accepted'):
            timings[key] = sum((reply.get('timings') or {}).get(key, 0) for reply in outputs)
        return dict(content='\n\n'.join(sections), stop_type='eos', timings=timings,
                    gpu_paced=any(reply.get('gpu_paced', False) for reply in outputs))


def finish_long_reply(response, generate, turns, budget, words, guide):
    answer = response['content'].strip()
    if guide:
        answer = guide.normalize(answer)
        response = dict(response, content=answer)
    truncated = response.get('stop_type') in TOKEN_STOPS
    short = count_words(answer) < words * .75
    unfinished = guide and (not guide.complete(answer) or any(
        count_words(body) < words * .55 / len(guide.headings) for body in guide.sections(answer).values()
    ))
    if not (truncated or short or unfinished):
        return response, False, False
    if guide:
        recovered = guide.recover(generate, turns, words, response)
        if recovered and count_words(recovered['content']) >= words * .75:
            return recovered, True, True
        return response, True, False
    retry_turns = [dict(turn) for turn in turns]
    target = round(words * (.86 if truncated else .98))
    retry_turns[0]['content'] += (
        f'\nAIM FOR {target} WORDS. PLAN YOUR PARAGRAPH LENGTHS AND FINISH THE WHOLE RESPONSE CLEANLY. '
        'USE THE AVAILABLE SPACE FOR EXAMPLES AND THE REQUESTED DETAILS.'
    )
    retry = generate(retry_turns, budget)
    retry_words = count_words(retry['content'])
    enough = retry_words >= words * .7
    longer = retry_words > count_words(answer)
    use_retry = retry.get('stop_type') not in TOKEN_STOPS and (truncated and enough or short and longer)
    return (retry if use_retry else response), True, False
