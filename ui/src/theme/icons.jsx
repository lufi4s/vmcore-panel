/* Heroicons (MIT) for the icons Astryx components draw themselves: menus, chevrons, status marks. */
import React from 'react';
import {
  ArrowDownIcon, ArrowTopRightOnSquareIcon, ArrowUpIcon, ArrowUpTrayIcon, ArrowsUpDownIcon, Bars2Icon, Bars3Icon,
  CalendarIcon, CheckCircleIcon, CheckIcon, ChevronDoubleLeftIcon, ChevronDoubleRightIcon, ChevronDownIcon,
  ChevronLeftIcon, ChevronRightIcon, ClipboardDocumentCheckIcon, ClipboardDocumentIcon, ClockIcon,
  EllipsisHorizontalIcon, ExclamationTriangleIcon, EyeSlashIcon, FunnelIcon, InformationCircleIcon,
  MagnifyingGlassIcon, MicrophoneIcon, StopIcon, ViewColumnsIcon, WrenchIcon, XCircleIcon, XMarkIcon,
} from '@heroicons/react/24/outline';

const use = (Svg) => <Svg width="1em" height="1em" aria-hidden="true" />;

export const icons = {
  close: use(XMarkIcon),
  chevronDown: use(ChevronDownIcon),
  chevronLeft: use(ChevronLeftIcon),
  chevronRight: use(ChevronRightIcon),
  chevronsLeft: use(ChevronDoubleLeftIcon),
  chevronsRight: use(ChevronDoubleRightIcon),
  check: use(CheckIcon),
  success: use(CheckCircleIcon),
  error: use(XCircleIcon),
  warning: use(ExclamationTriangleIcon),
  info: use(InformationCircleIcon),
  calendar: use(CalendarIcon),
  clock: use(ClockIcon),
  externalLink: use(ArrowTopRightOnSquareIcon),
  menu: use(Bars3Icon),
  moreHorizontal: use(EllipsisHorizontalIcon),
  search: use(MagnifyingGlassIcon),
  upload: use(ArrowUpTrayIcon),
  arrowUp: use(ArrowUpIcon),
  arrowDown: use(ArrowDownIcon),
  arrowsUpDown: use(ArrowsUpDownIcon),
  funnel: use(FunnelIcon),
  eyeSlash: use(EyeSlashIcon),
  viewColumns: use(ViewColumnsIcon),
  copy: use(ClipboardDocumentIcon),
  checkDouble: use(ClipboardDocumentCheckIcon),
  wrench: use(WrenchIcon),
  stop: use(StopIcon),
  microphone: use(MicrophoneIcon),
  drag: use(Bars2Icon),
};
