import React from 'react';
import { Package } from 'lucide-react';
import pythonIcon from '../assets/program-icons/python.webp';
import vlcIcon from '../assets/program-icons/vlc.webp';
import zip7Icon from '../assets/program-icons/7zip.webp';
import arduinoIcon from '../assets/program-icons/arduino.webp';
import eclipseIcon from '../assets/program-icons/eclipse.webp';
import vscodeIcon from '../assets/program-icons/vscode.webp';

function GitIcon({ size = 24 }) {
  return <svg viewBox="0 0 64 64" width={size} height={size} aria-hidden="true" className="program-logo-svg">
    <rect x="12" y="12" width="40" height="40" rx="8" transform="rotate(45 32 32)" fill="#F05033"/>
    <path d="M26 26a4 4 0 1 1 3 3.87V40.4a4 4 0 1 1-2 0V29.87A4 4 0 0 1 26 26zm12 12a4 4 0 1 1-3-3.87v-5.26l-4-4" fill="none" stroke="#fff" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round"/>
  </svg>;
}

const imageIcons = {
  python: pythonIcon,
  vscode: vscodeIcon,
  eclipse: eclipseIcon,
  arduino: arduinoIcon,
  '7zip': zip7Icon,
  vlc: vlcIcon,
};

function iconData({ name = '', groupId = '', packageId = '' }) {
  const id = String(packageId || groupId).toLowerCase().replace(/^winget:/, '');
  const label = name.toLowerCase().trim();
  const known = id === 'python' || id === 'python-lab' || /^python\.python\.3\.\d+$/.test(id) ? 'python'
    : id === 'git.git' ? 'git'
    : id === 'microsoft.visualstudiocode' ? 'vscode'
    : id === 'eclipsefoundation.eclipse.java' ? 'eclipse'
    : id === 'arduinosa.ide.stable' ? 'arduino'
    : id === '7zip.7zip' ? '7zip'
    : id === 'videolan.vlc' ? 'vlc' : null;
  const byName = /^(python|python 실습환경)(?: 3\.\d+(?:\.\d+)?)?$/.test(label) ? 'python'
    : label === 'git' ? 'git'
    : ['visual studio code', 'vscode', 'vs code'].includes(label) ? 'vscode'
    : ['eclipse', 'eclipse ide', 'eclipse (jdk 21)'].includes(label) ? 'eclipse'
    : ['arduino', 'arduino ide'].includes(label) ? 'arduino'
    : ['7-zip', '7zip'].includes(label) ? '7zip'
    : ['vlc', 'vlc media player'].includes(label) ? 'vlc' : null;
  const key = known || byName;
  if (key === 'git') return { type: 'svg', svg: GitIcon };
  if (key && imageIcons[key]) return { type: 'img', src: imageIcons[key] };
  return { type: 'fallback' };
}

export default function ProgramIcon({ name, groupId, packageId, size = 24, fallback = null }) {
  const picked = iconData({ name, groupId, packageId });
  if (picked.type === 'img') {
    return <span className="program-logo" aria-hidden="true"><img src={picked.src} alt="" width={size} height={size} className="program-logo-img" /></span>;
  }
  if (picked.type === 'svg') {
    const Icon = picked.svg;
    return <span className="program-logo" aria-hidden="true"><Icon size={size} /></span>;
  }
  return fallback || <Package size={size} aria-hidden="true" />;
}
