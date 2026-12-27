def find_new_lonely_seats(
    row_seats,
    occupied_before,
    selected_numbers,
    allow_last_pair_split=False,
    total_free_in_event=None,
):
    ordered = sorted(row_seats, key=lambda x: x[0])
    num_to_label = {num: label for num, label in ordered}
    numbers = [num for num, _ in ordered]

    if allow_last_pair_split and total_free_in_event == 2 and len(selected_numbers) == 1:
        free_in_row = [n for n in numbers if n not in occupied_before]
        if len(free_in_row) == 2 and abs(free_in_row[0] - free_in_row[1]) == 1:
            return []

    def is_lonely(idx, occupied):
        num = numbers[idx]
        if num in occupied:
            return False
        left_taken = idx == 0 or numbers[idx - 1] in occupied
        right_taken = idx == len(numbers) - 1 or numbers[idx + 1] in occupied
        return left_taken and right_taken

    occupied_after = occupied_before | selected_numbers
    newly_lonely = []

    for idx, num in enumerate(numbers):
        if num in occupied_after:
            continue
        if is_lonely(idx, occupied_after) and not is_lonely(idx, occupied_before):
            newly_lonely.append(num_to_label[num])

    return newly_lonely
