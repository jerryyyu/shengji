/** Opens `dialog` as a modal. A WebView without `showModal` (iOS 15.0 to 15.3,
 *  which the app allows) knows no top layer: the dialog is shown where it
 *  stands, by its own fixed box. `data-modal` marks one in the top layer, as
 *  `:modal` does from iOS 15.6. */
export function openModal(dialog: HTMLDialogElement): void {
  if (typeof dialog.showModal === "function") {
    dialog.showModal();
    dialog.dataset.modal = "";
  } else dialog.setAttribute("open", "");
}

export function closeModal(dialog: HTMLDialogElement): void {
  if (typeof dialog.close === "function") dialog.close();
  else dialog.removeAttribute("open");
}
