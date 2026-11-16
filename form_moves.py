"""Drive form attack animations carried by the partner (Roxas), in animation slots nothing else uses.

Form move sets number moves like Sora's (151-155 ground combo, 181-185 air combo) but animate them
differently. trim_mset.py copies the form's animation for each move into the slot listed here, and main.py
plays that slot while the other player is in the form. Slots 20-39, 44-51, 74-129, ... are empty in Sora's,
Donald's and every form's move set.

Form numbers: 1 Valor, 2 Wisdom, 3 Limit, 4 Master, 5 Final, 6 Anti (save +0x3524).
"""
FORM_FILES = {
    5: "P_EX100_ULTF.mset",  # Final
}

FORM_MOVES = {
    5: {151: 100, 152: 101, 153: 102, 154: 103, 181: 104, 182: 105, 183: 106},
}
