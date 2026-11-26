// The page's icons, from Font Awesome (free set). They're SVGs bundled into
// the page, so nothing is loaded from a CDN, and only these icons are included.
// Each one is decorative: the button or text next to it says what it means.
import { FontAwesomeIcon } from "@fortawesome/react-fontawesome";
import { faClock } from "@fortawesome/free-regular-svg-icons";
import { faGlobe, faGripVertical, faLocationDot, faLock } from "@fortawesome/free-solid-svg-icons";

const icon = (definition) => (props) => <FontAwesomeIcon icon={definition} aria-hidden="true" {...props} />;

export const DragIcon = icon(faGripVertical);    // reorder handle
export const LocateIcon = icon(faLocationDot);   // "show on the map"
export const PublicIcon = icon(faGlobe);         // a pin everyone can see
export const PrivateIcon = icon(faLock);         // a pin only you can see
export const DueIcon = icon(faClock);            // due date
