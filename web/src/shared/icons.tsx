// One icon set: 24px grid, 2.2 stroke, round caps.
import type { ReactNode } from "react";

function make(body: ReactNode, fill = false) {
  return function Icon({ size = 22 }: { size?: number }) {
    return (
      <svg
        viewBox="0 0 24 24"
        width={size}
        height={size}
        aria-hidden
        fill={fill ? "currentColor" : "none"}
        stroke="currentColor"
        strokeWidth={2.2}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        {body}
      </svg>
    );
  };
}

export const IconUp = make(<path d="M5.5 15 12 8.5l6.5 6.5" />);
export const IconDown = make(<path d="m5.5 9 6.5 6.5L18.5 9" />);
export const IconPlus = make(<path d="M12 5v14M5 12h14" />);
export const IconList = make(<path d="M4 7h16M4 12h16M4 17h9" />);
export const IconMe = make(
  <>
    <circle cx="12" cy="8.5" r="3.7" />
    <path d="M4.8 19.5c1.3-3.4 4-5 7.2-5s5.9 1.6 7.2 5" />
  </>,
);
export const IconClose = make(<path d="m6.5 6.5 11 11m0-11-11 11" />);
export const IconCheck = make(<path d="m5 12.5 4.5 4.5L19 7.5" />);
export const IconPlay = make(<path d="M8 5.5v13l10.5-6.5z" />, true);
export const IconPause = make(<path d="M8.5 6v12M15.5 6v12" />);
export const IconSkip = make(<path d="m6 6 8 6-8 6zM18 6v12" />);
export const IconNote = make(
  <>
    <path d="M9 17.5V6l10-2v11.5" />
    <circle cx="6.5" cy="17.5" r="2.5" />
    <circle cx="16.5" cy="15.5" r="2.5" />
  </>,
);
export const IconTv = make(
  <>
    <rect x="3.5" y="5" width="17" height="11.5" rx="2" />
    <path d="M8.5 20h7" />
  </>,
);
