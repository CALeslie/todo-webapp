// A modal <dialog>: shown while `open` is true. `onClose` runs when it closes
// itself (the Escape key), so the parent can set `open` back to false.
import { useEffect, useRef } from "react";

export default function Dialog({ open, onClose, children, ...props }) {
  const ref = useRef(null);

  useEffect(() => {
    const dialog = ref.current;
    if (open && !dialog.open) {
      dialog.showModal();
      // Focus the field marked data-autofocus, if any (React's autoFocus runs
      // before the dialog is open, when nothing in it can take focus yet).
      dialog.querySelector("[data-autofocus]")?.focus();
    }
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog ref={ref} onClose={onClose} {...props}>
      {open && children}
    </dialog>
  );
}
