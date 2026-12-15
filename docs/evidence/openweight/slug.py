import string

ALPHABET = string.ascii_letters + string.digits

import random

def generate(length=6):
    return ''.join(random.choice(ALPHABET) for _ in range(length))

def is_valid(slug):
    return all(char in ALPHABET for char in slug) if slug else False