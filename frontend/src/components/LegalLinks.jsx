// Links to the privacy policy and terms of use, shown at the bottom of the
// login card and of the to-do page. The pages themselves are plain HTML in
// frontend/public, not part of the React app.
export default function LegalLinks() {
  return (
    <p className="legal-links">
      <a href="/privacy.html">Privacy policy</a>
      {" · "}
      <a href="/terms.html">Terms of use</a>
    </p>
  );
}
