import { getRuntimeConfig } from "./runtime-config";

const links = getRuntimeConfig()?.links;

export const HELP_DOCUMENTATION_URL =
  links?.helpDocumentation?.trim() ||
  import.meta.env.VITE_HELP_DOCUMENTATION_URL?.trim() ||
  "https://github.com/mitchellrevil/community-brief#readme";

export const DIGITAL_HUB_REPORT_URL =
  links?.supportRequest?.trim() ||
  import.meta.env.VITE_SUPPORT_REQUEST_URL?.trim() ||
  "https://github.com/mitchellrevil/community-brief/issues";
