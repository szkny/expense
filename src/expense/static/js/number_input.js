export function bindNumberInput(input) {
  const formatValue = () => {
    const cursor = input.selectionStart ?? input.value.length;
    const digitsBeforeCursor = input.value
      .slice(0, cursor)
      .replace(/\D/g, "").length;
    const formatted = input.value
      .replace(/\D/g, "")
      .replace(/\B(?=(\d{3})+(?!\d))/g, ",");

    if (input.value === formatted) return;

    input.value = formatted;
    let nextCursor = 0;
    let digitCount = 0;
    while (nextCursor < formatted.length && digitCount < digitsBeforeCursor) {
      if (/\d/.test(formatted[nextCursor])) digitCount += 1;
      nextCursor += 1;
    }
    input.setSelectionRange(nextCursor, nextCursor);
  };

  input.addEventListener("input", formatValue);
  formatValue();
}

export function getNumberInputValue(input) {
  return input.value.replace(/,/g, "");
}
