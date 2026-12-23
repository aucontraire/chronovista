/**
 * Scroll `row` inside `container` only, never an ancestor or the window.
 *
 * `Element.scrollIntoView` scrolls every scrollable ancestor and the window to
 * reveal the row, which moves the panel and the page. This computes the offset
 * from the two bounding boxes and scrolls the one container.
 *
 * "center" always issues the scroll (a zero delta is a no-op for the browser);
 * "nearest" moves only as far as needed and does nothing when the row is
 * already fully visible.
 */
export function scrollWithin(
  container: HTMLElement,
  row: Element,
  align: "center" | "nearest",
  behavior: ScrollBehavior
): void {
  const box = container.getBoundingClientRect();
  const rect = row.getBoundingClientRect();
  let delta = 0;
  if (align === "center") {
    delta = rect.top + rect.height / 2 - (box.top + box.height / 2);
  } else if (rect.top < box.top) {
    delta = rect.top - box.top;
  } else if (rect.bottom > box.bottom) {
    delta = rect.bottom - box.bottom;
  } else {
    return;
  }
  if (align === "nearest" && delta === 0) return;
  container.scrollTo({ top: container.scrollTop + delta, behavior });
}
