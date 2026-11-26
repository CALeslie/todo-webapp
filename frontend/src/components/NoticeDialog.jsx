// Shown to you when an admin has deleted one of your public pins. Notices
// come one at a time; dismissing one tells the server, so it won't come back.
import { formatDue } from "../format.js";
import Dialog from "./Dialog.jsx";

export default function NoticeDialog({ notice, onDismiss }) {
  if (!notice) return null;
  const dismiss = () => onDismiss(notice);
  return (
    // A new dialog for each notice (the key), so each one pops up on its own.
    <Dialog key={notice.id} open onClose={dismiss} aria-labelledby="notice-heading">
      <h2 id="notice-heading">An admin removed one of your public pins</h2>
      <p>Your to-do <strong>"{notice.pin_title}"</strong> was deleted.</p>
      <p className="muted">Reason given:</p>
      <p className="quote">{notice.reason}</p>
      {notice.ban_until && (
        <p className="ban">
          You can't make pins public until {formatDue(notice.ban_until)}. Your other public pins have
          been made private. You can still use your own list and map.
        </p>
      )}
      <p className="muted">Removed {formatDue(notice.created_at)}.</p>
      <div className="buttons">
        <button type="button" className="primary" data-autofocus onClick={dismiss}>OK</button>
      </div>
    </Dialog>
  );
}
