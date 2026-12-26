"""Small exact relations for questions where reversing the direction changes the answer."""
import re

# Equilibrium phase changes for ordinary substances, with latent heat at constant pressure.
TRANSITIONS = {
    ('solid', 'liquid'): 'melting',
    ('liquid', 'gas'): 'vaporization',
    ('solid', 'gas'): 'sublimation',
    ('gas', 'solid'): 'deposition',
    ('gas', 'liquid'): 'condensation',
    ('liquid', 'solid'): 'freezing',
}
ENERGY = {'solid': 0, 'liquid': 1, 'gas': 2}
BY_NAME = {name: pair for pair, name in TRANSITIONS.items()}
BY_NAME.update(evaporation=('liquid', 'gas'), boiling=('liquid', 'gas'),
               vaporisation=('liquid', 'gas'), solidification=('liquid', 'solid'))


def phase_change(question):
    text = question.casefold().strip().rstrip('?.!')
    match = re.fullmatch(r'(?:what (?:is|do you call) (?:the )?(?:change|transition) from |'
                         r'what is it called when )(?:a )?(\w+) (?:to|becomes|turns into) (?:a )?(\w+)', text)
    if match:
        name = TRANSITIONS.get(match.groups())
        return f'THAT PHASE CHANGE IS {name.upper()}.' if name else None
    match = re.fullmatch(
        r'(?:(?:what is|what.s|explain|describe) the difference between |compare |'
        r'how (?:do you distinguish|does) )(\w+) (?:and|with|differ from|from) (\w+)', text)
    if not match or not all(term in BY_NAME for term in match.groups()):
        return None
    if BY_NAME[match[1]] == BY_NAME[match[2]]:
        return None
    parts = []
    for term in match.groups():
        source, target = BY_NAME[term]
        heat = 'absorbs' if ENERGY[source] < ENERGY[target] else 'releases'
        parts.append(f'During {term}, a {source} becomes a {target} and {heat} heat.')
    return ' '.join(parts).upper()
