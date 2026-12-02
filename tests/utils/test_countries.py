from policosm.utils.countries import is_right_hand_drive, right_hand_drive_countries


def test_right_hand_drive():
    assert is_right_hand_drive('gbr') and is_right_hand_drive('GBR') and is_right_hand_drive('jpn')
    assert not is_right_hand_drive('fra')
    assert not is_right_hand_drive(None)
    assert isinstance(right_hand_drive_countries, frozenset)
    assert all(len(c) == 3 and c.islower() for c in right_hand_drive_countries)
