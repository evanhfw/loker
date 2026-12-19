import React from 'react';

/**
 * Clean inline duotone geometric SVG spot illustrations.
 * Strictly placed only in:
 * 1) Hero /jobs & Match My Resume CTA banner (when resume not uploaded)
 * 2) Empty state /jobs (0 filter matches)
 * 3) Empty state /tracker (0 applications in stage)
 */

export const HeroResumeMatchSpot: React.FC<{ className?: string }> = ({
  className = 'h-18 w-18',
}) => (
  <svg
    viewBox="0 0 80 80"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    className={className}
    aria-hidden="true"
  >
    {/* Soft back card */}
    <rect
      x="10"
      y="16"
      width="44"
      height="52"
      rx="10"
      transform="rotate(-6 10 16)"
      fill="#EEF2FF"
      stroke="#C7D2FE"
      strokeWidth="1.5"
    />
    {/* Front CV sheet */}
    <rect
      x="20"
      y="12"
      width="46"
      height="54"
      rx="10"
      fill="#FFFFFF"
      stroke="#4F46E5"
      strokeWidth="1.75"
    />
    {/* Header block */}
    <rect x="28" y="21" width="14" height="6" rx="3" fill="#4F46E5" />
    <rect x="45" y="22.5" width="12" height="3" rx="1.5" fill="#C7D2FE" />
    {/* Resume lines */}
    <rect x="28" y="33" width="30" height="3.5" rx="1.75" fill="#E2E8F0" />
    <rect x="28" y="40.5" width="24" height="3.5" rx="1.75" fill="#E2E8F0" />
    <rect x="28" y="48" width="27" height="3.5" rx="1.75" fill="#EEF2FF" />
    {/* Verified match badge */}
    <circle cx="59" cy="56" r="12" fill="#ECFDF5" stroke="#10B981" strokeWidth="1.75" />
    <path
      d="M54.5 56.2L57.5 59.2L63.8 52.8"
      stroke="#059669"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    {/* AI Sky Sparkle */}
    <path
      d="M64 14L65.4 18.1L69.5 19.5L65.4 20.9L64 25L62.6 20.9L58.5 19.5L62.6 18.1L64 14Z"
      fill="#0EA5E9"
    />
  </svg>
);

export const EmptySearchSpot: React.FC<{ className?: string }> = ({
  className = 'h-16 w-16',
}) => (
  <svg
    viewBox="0 0 72 72"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    className={className}
    aria-hidden="true"
  >
    <rect
      x="10"
      y="14"
      width="44"
      height="40"
      rx="10"
      fill="#EEF2FF"
      stroke="#C7D2FE"
      strokeWidth="1.5"
    />
    <rect x="18" y="23" width="22" height="3.5" rx="1.75" fill="#C7D2FE" />
    <rect x="18" y="31" width="16" height="3.5" rx="1.75" fill="#C7D2FE" />
    <rect x="18" y="39" width="12" height="3.5" rx="1.75" fill="#E2E8F0" />
    {/* Geometric magnifying glass */}
    <circle cx="46" cy="44" r="12" fill="#FFFFFF" stroke="#4F46E5" strokeWidth="2" />
    <circle cx="46" cy="44" r="6" fill="#F0F9FF" />
    <path
      d="M54.8 52.8L62 60"
      stroke="#4F46E5"
      strokeWidth="2.5"
      strokeLinecap="round"
    />
    <path
      d="M57 14L58.1 17.2L61.3 18.3L58.1 19.4L57 22.6L55.9 19.4L52.7 18.3L55.9 17.2L57 14Z"
      fill="#0EA5E9"
    />
  </svg>
);

export const EmptyTrackerSpot: React.FC<{ className?: string }> = ({
  className = 'h-16 w-16',
}) => (
  <svg
    viewBox="0 0 72 72"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    className={className}
    aria-hidden="true"
  >
    {/* Folder base */}
    <path
      d="M12 23C12 19.6863 14.6863 17 18 17H28.5L33 22H54C57.3137 22 60 24.6863 60 28V51C60 54.3137 57.3137 57 54 57H18C14.6863 57 12 54.3137 12 51V23Z"
      fill="#EEF2FF"
      stroke="#C7D2FE"
      strokeWidth="1.5"
    />
    {/* Floating stage card */}
    <rect
      x="20"
      y="29"
      width="32"
      height="20"
      rx="6"
      fill="#FFFFFF"
      stroke="#4F46E5"
      strokeWidth="1.75"
    />
    <circle cx="27" cy="36" r="2.5" fill="#0EA5E9" />
    <rect x="32" y="34.5" width="14" height="3" rx="1.5" fill="#4F46E5" />
    <rect x="25" y="42" width="21" height="2.8" rx="1.4" fill="#E2E8F0" />
    {/* Sparkle accent */}
    <circle cx="56" cy="17" r="3" fill="#0EA5E9" fillOpacity="0.25" />
    <circle cx="56" cy="17" r="1.5" fill="#0EA5E9" />
  </svg>
);
