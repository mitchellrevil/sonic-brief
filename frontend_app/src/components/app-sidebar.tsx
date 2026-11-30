import React, { useState } from "react";
import { Link } from "@tanstack/react-router";
import {
  BarChart3,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  FileAudio,
  FileText,
  LogOut,
  Mic,
  MoreHorizontal,
  Trash2,
  Upload,
  User,
  UserCog,
  Users,
} from "lucide-react";
import type { LinkOptions } from "@tanstack/react-router";
import { useTutorialOptional } from "@/app/contexts/tutorial-context";
import { isDevelopmentBannerEnabled } from "@/components/development-server-banner";
import { SonicBrand } from "@/components/sonic-brand";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useAuthActions } from "@/shared/session/hooks/useAuthActions";
import { useMicrosoftAccessToken } from "@/shared/session/hooks/useMicrosoftAccessToken";
import { useMicrosoftProfileImage } from "@/shared/session/hooks/useMicrosoftProfileImage";
import { useUserPermissions } from "@/hooks/usePermissions";
import { getStorageItem, setStorageItem } from "@/lib/storage";
import { cn } from "@/lib/utils";
import { PermissionLevel, hasPermissionLevel } from "@/types/permissions";

interface NavItemConfig {
  id: string;
  icon: React.ElementType;
  label: string;
  to: LinkOptions["to"];
  mobileShortLabel?: string;
}

interface NavSectionConfig {
  id: string;
  label?: string;
  minPermission?: PermissionLevel;
  items: ReadonlyArray<NavItemConfig>;
}

type UserMenuAction = "tutorial" | "toggleLayout";

type UserMenuEntry =
  | {
      id: string;
      kind: "route";
      icon: React.ElementType;
      label: string;
      to: LinkOptions["to"];
    }
  | {
      id: string;
      kind: "external";
      icon: React.ElementType;
      label: string;
      href: string;
    }
  | {
      id: string;
      kind: "action";
      icon: React.ElementType;
      label: string;
      action: UserMenuAction;
    };

const PRIMARY_NAV_ITEMS: ReadonlyArray<NavItemConfig> = [
  {
    id: "record-upload",
    icon: Mic,
    label: "Record & upload",
    to: "/simple-upload",
    mobileShortLabel: "Record",
  },
  {
    id: "media-upload",
    icon: Upload,
    label: "Media upload",
    to: "/audio-upload",
    mobileShortLabel: "Media",
  },
  {
    id: "my-files",
    icon: FileAudio,
    label: "Files",
    to: "/audio-recordings",
    mobileShortLabel: "My",
  },
  {
    id: "shared-files",
    icon: Users,
    label: "Shared files",
    to: "/audio-recordings/shared",
    mobileShortLabel: "Shared",
  },
];

const EDITOR_NAV_ITEMS: ReadonlyArray<NavItemConfig> = [
  {
    id: "prompt-management",
    icon: FileText,
    label: "Templates",
    to: "/prompt-management",
  },
  { id: "analytics", icon: BarChart3, label: "Analytics", to: "/analytics" },
];

const MODERATOR_NAV_ITEMS: ReadonlyArray<NavItemConfig> = [
  {
    id: "all-files",
    icon: FileAudio,
    label: "All Files",
    to: "/admin/all-jobs",
  },
];

const ADMIN_NAV_ITEMS: ReadonlyArray<NavItemConfig> = [
  {
    id: "user-management",
    icon: UserCog,
    label: "Users",
    to: "/admin/user-management",
  },
  {
    id: "deleted-files",
    icon: Trash2,
    label: "Deleted Files",
    to: "/admin/deleted-jobs",
  },
];

const HELP_NAV_ITEM: NavItemConfig = {
  id: "help",
  icon: CircleHelp,
  label: "Help",
  to: "/help",
};

const NAV_SECTIONS: ReadonlyArray<NavSectionConfig> = [
  { id: "primary", items: PRIMARY_NAV_ITEMS },
  {
    id: "editor",
    label: "Editor",
    minPermission: PermissionLevel.EDITOR,
    items: EDITOR_NAV_ITEMS,
  },
  {
    id: "moderator",
    label: "Moderator",
    minPermission: PermissionLevel.MODERATOR,
    items: MODERATOR_NAV_ITEMS,
  },
  {
    id: "admin",
    label: "User Admin",
    minPermission: PermissionLevel.ADMIN,
    items: ADMIN_NAV_ITEMS,
  },
];

export function getVisibleNavSections(
  userPermission?: PermissionLevel,
): ReadonlyArray<NavSectionConfig> {
  return NAV_SECTIONS.filter((section) => {
    if (!section.minPermission) return true;
    if (!userPermission) return false;
    return hasPermissionLevel(userPermission, section.minPermission);
  });
}

const BASE_USER_MENU_ENTRIES: ReadonlyArray<UserMenuEntry> = [
  {
    id: "profile",
    kind: "route",
    icon: User,
    label: "Profile Settings",
    to: "/profile",
  },
  {
    id: "suggest-template",
    kind: "route",
    icon: FileText,
    label: "Suggest a template?",
    to: "/suggest-template",
  },
  {
    id: "tutorial",
    kind: "action",
    icon: BookOpen,
    label: "Replay Tutorial",
    action: "tutorial",
  },
  {
    id: "help",
    kind: "route",
    icon: CircleHelp,
    label: "Help",
    to: "/help",
  },
];

interface AppSidebarProps {
  children?: React.ReactNode;
}

const getUserInitials = (email?: string) => {
  if (!email) return "U";
  return email.split("@")[0].slice(0, 2).toUpperCase();
};

const getPermissionColor = (permission?: string) => {
  switch (permission) {
    case "manage":
      return "bg-red-100 text-red-800 border-red-200";
    case "edit":
      return "bg-yellow-100 text-yellow-800 border-yellow-200";
    case "view":
      return "bg-blue-100 text-blue-800 border-blue-200";
    default:
      return "bg-gray-100 text-gray-800 border-gray-200";
  }
};

const readBooleanStorage = (key: string, fallback: boolean) => {
  const raw = getStorageItem(key, JSON.stringify(fallback));
  try {
    return JSON.parse(raw) as boolean;
  } catch {
    return fallback;
  }
};

export function AppSidebar({ children }: AppSidebarProps) {
  const [isOpen, setIsOpen] = useState(() =>
    readBooleanStorage("sidebarOpen", true),
  );
  const [sidebarLayout, setSidebarLayout] = useState(() =>
    getStorageItem("sidebarLayout", "left"),
  );

  const { data: userPermissions } = useUserPermissions();
  const { signOut } = useAuthActions();
  const tutorialContext = useTutorialOptional();
  const startTutorial = tutorialContext?.startTutorial ?? (() => {});
  const msAccessToken = useMicrosoftAccessToken();
  const profileImage = useMicrosoftProfileImage(msAccessToken || null);

  const userPermission = userPermissions?.permission;

  const visibleDesktopSections = getVisibleNavSections(userPermission);
  const visibleMobileMoreSections = visibleDesktopSections.filter(
    (section) => section.id !== "primary",
  );

  const toggleSidebar = () => {
    const newState = !isOpen;
    setIsOpen(newState);
    setStorageItem("sidebarOpen", JSON.stringify(newState));
  };

  const toggleSidebarLayout = () => {
    const newLayout = sidebarLayout === "left" ? "top" : "left";
    setSidebarLayout(newLayout);
    setStorageItem("sidebarLayout", newLayout);
  };

  const handleLogout = () => {
    void signOut().then(() => {
      window.location.replace("/login");
    });
  };

  const handleUserMenuAction = (action: UserMenuAction) => {
    if (action === "tutorial") {
      startTutorial();
      return;
    }

    toggleSidebarLayout();
  };

  const userMenuEntries: Array<UserMenuEntry> = [
    ...BASE_USER_MENU_ENTRIES,
    {
      id: "layout-toggle",
      kind: "action",
      icon: ChevronLeft,
      label:
        sidebarLayout === "top"
          ? "Switch to Left Sidebar"
          : "Switch to Top Bar",
      action: "toggleLayout",
    },
  ];

  const renderDesktopLink = (item: NavItemConfig) => (
    <Link
      key={item.id}
      to={item.to}
      aria-label={sidebarLayout === "left" && !isOpen ? item.label : undefined}
      className={cn(
        "hover:bg-sidebar-accent hover:text-sidebar-accent-foreground flex items-center rounded-lg px-2 py-1.5 transition-colors",
        sidebarLayout === "left" ? "w-full" : "",
      )}
      activeProps={{
        className: "bg-sidebar-accent text-sidebar-accent-foreground",
        "aria-current": "page",
      }}
    >
      <item.icon className="h-5 w-5" />
      <span
        className={cn(
          "ml-3 hidden",
          sidebarLayout === "top" ? "inline" : isOpen && "inline",
        )}
      >
        {item.label}
      </span>
    </Link>
  );

  const renderMobileSection = (section: NavSectionConfig) => (
    <React.Fragment key={section.id}>
      {section.label && <DropdownMenuLabel>{section.label}</DropdownMenuLabel>}
      {section.items.map((item) => (
        <DropdownMenuItem key={item.id} asChild>
          <Link
            to={item.to}
            className="flex items-center"
            activeProps={{ "aria-current": "page" }}
            aria-label={item.label}
          >
            <item.icon className="mr-2 h-4 w-4" />
            <span>{item.label}</span>
          </Link>
        </DropdownMenuItem>
      ))}
    </React.Fragment>
  );

  const renderUserMenuEntry = (entry: UserMenuEntry) => {
    if (entry.kind === "route") {
      return (
        <DropdownMenuItem key={entry.id} asChild>
          <Link
            to={entry.to}
            className="flex items-center"
            activeProps={{ "aria-current": "page" }}
            aria-label={entry.label}
          >
            <entry.icon className="mr-2 h-4 w-4" />
            <span>{entry.label}</span>
          </Link>
        </DropdownMenuItem>
      );
    }

    if (entry.kind === "external") {
      return (
        <DropdownMenuItem key={entry.id} asChild>
          <a
            href={entry.href}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center"
            aria-label={entry.label}
          >
            <entry.icon className="mr-2 h-4 w-4" />
            <span>{entry.label}</span>
          </a>
        </DropdownMenuItem>
      );
    }

    return (
      <DropdownMenuItem
        key={entry.id}
        onClick={() => handleUserMenuAction(entry.action)}
      >
        <entry.icon className="mr-2 h-4 w-4" />
        <span>{entry.label}</span>
      </DropdownMenuItem>
    );
  };

  return (
    <div className="flex min-h-screen flex-col">
      <nav
        aria-label="Primary"
        className={cn(
          "border-border bg-background fixed right-0 left-0 z-50 border-t pb-[env(safe-area-inset-bottom)] md:hidden",
          isDevelopmentBannerEnabled ? "bottom-8" : "bottom-0",
        )}
      >
        <ul className="flex h-16 items-center justify-around px-2">
          {PRIMARY_NAV_ITEMS.slice(0, 4).map((item) => (
            <li key={item.id}>
              <Link
                to={item.to}
                aria-label={item.label}
                className="text-foreground hover:bg-muted flex min-h-[2.75rem] min-w-16 flex-col items-center justify-center rounded-lg px-2 py-1.5 transition-colors"
                activeProps={{
                  className: "bg-accent text-accent-foreground",
                  "aria-current": "page",
                }}
              >
                <item.icon className="h-5 w-5" />
                <span className="mt-1 max-w-[8ch] truncate text-[0.7rem]">
                  {item.mobileShortLabel ?? item.label.split(" ")[0]}
                </span>
              </Link>
            </li>
          ))}

          <li>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  className="text-foreground hover:bg-muted flex min-h-[2.75rem] min-w-16 flex-col items-center justify-center px-2 py-1.5"
                  aria-label="More menu"
                >
                  <MoreHorizontal className="h-5 w-5" />
                  <span className="mt-1 text-[0.7rem]">More</span>
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" side="top" className="mb-2 w-56">
                {visibleMobileMoreSections.map(renderMobileSection)}

                <DropdownMenuSeparator />
                {BASE_USER_MENU_ENTRIES.map(renderUserMenuEntry)}

                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onClick={handleLogout}
                  className="text-red-400 focus:text-red-300"
                >
                  <LogOut className="mr-2 h-4 w-4" />
                  <span>Logout</span>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </li>
        </ul>
      </nav>

      <div
        className={cn(
          "bg-sidebar text-sidebar-foreground border-sidebar-border hidden transition-all duration-300 ease-in-out md:fixed md:top-0 md:left-0 md:z-40 md:flex",
          sidebarLayout === "top"
            ? "md:h-16 md:w-full md:flex-row md:border-b"
            : cn(
                isDevelopmentBannerEnabled
                  ? "md:h-[calc(100vh-2rem)]"
                  : "md:h-full",
                "md:flex-col md:border-r",
                isOpen ? "md:w-64" : "md:w-16",
              ),
        )}
      >
        {sidebarLayout === "left" && (
          <Button
            variant="ghost"
            className="border-sidebar-border bg-sidebar-accent text-sidebar-accent-foreground hover:bg-sidebar-accent/80 absolute z-50 h-8 w-8 rounded-full border p-0 md:top-4 md:-right-4"
            onClick={toggleSidebar}
            aria-label={isOpen ? "Collapse sidebar" : "Expand sidebar"}
          >
            {isOpen ? <ChevronLeft /> : <ChevronRight />}
          </Button>
        )}

        <div
          className={cn(
            "flex h-full min-h-0 w-full",
            sidebarLayout === "top" ? "md:flex-row" : "md:flex-col",
          )}
        >
          <div
            className={cn(
              "bg-sidebar flex shrink-0 items-center justify-center",
              sidebarLayout === "top" ? "h-12 px-3" : "h-24 w-full",
            )}
          >
            <SonicBrand compact={sidebarLayout === "top" || !isOpen} />
          </div>

          <nav
            aria-label="Primary"
            className={cn(
              "flex min-h-0 flex-1 p-4",
              sidebarLayout === "top"
                ? "flex-row space-y-0 space-x-2"
                : cn(
                    "hide-scrollbar flex-col space-y-1 space-x-0 overflow-y-auto",
                    !isOpen && "items-center",
                  ),
            )}
          >
            {visibleDesktopSections.map((section) => (
              <React.Fragment key={section.id}>
                {sidebarLayout === "left" && isOpen && section.label && (
                  <div className="mx-2 my-3 flex items-center">
                    <div className="bg-sidebar-border h-px flex-grow" />
                    <span className="text-sidebar-foreground/60 px-3 text-xs font-medium tracking-wider uppercase">
                      {section.label}
                    </span>
                    <div className="bg-sidebar-border h-px flex-grow" />
                  </div>
                )}

                {section.items.map(renderDesktopLink)}
              </React.Fragment>
            ))}
          </nav>

          <div className="flex-shrink-0">
            {sidebarLayout === "top" && (
              <div className="mr-4 flex items-center space-x-2">
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="ghost"
                      className="hover:bg-sidebar-accent h-full space-x-3 px-3 py-3"
                    >
                      <Avatar className="h-8 w-8">
                        {profileImage && (
                          <AvatarImage
                            src={profileImage}
                            alt="Microsoft profile"
                          />
                        )}
                        <AvatarFallback className="bg-sidebar-accent text-sidebar-accent-foreground text-xs font-medium">
                          {getUserInitials(userPermissions?.email)}
                        </AvatarFallback>
                      </Avatar>
                      {userPermissions && (
                        <div className="min-w-0 items-start text-left">
                          <span className="text-sidebar-foreground block max-w-[180px] truncate text-sm font-medium">
                            {userPermissions.email}
                          </span>
                          <Badge
                            variant="outline"
                            className={cn(
                              "h-4 px-1.5 py-0.5 text-xs",
                              getPermissionColor(userPermissions.permission),
                            )}
                          >
                            {userPermissions.permission}
                          </Badge>
                        </div>
                      )}
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-64">
                    {userPermissions && (
                      <div className="border-b px-3 py-2">
                        <div className="text-sm font-medium">
                          {userPermissions.email}
                        </div>
                        <div className="mt-1">
                          <Badge
                            variant="outline"
                            className={cn(
                              "px-2 py-0.5 text-xs",
                              getPermissionColor(userPermissions.permission),
                            )}
                          >
                            {userPermissions.permission}
                          </Badge>
                        </div>
                      </div>
                    )}

                    {userMenuEntries.map(renderUserMenuEntry)}
                  </DropdownMenuContent>
                </DropdownMenu>

                <Button
                  variant="ghost"
                  className="h-full px-3 py-3 text-red-400 hover:bg-red-900/20 hover:text-red-300"
                  onClick={handleLogout}
                  aria-label="Logout"
                >
                  <LogOut className="h-5 w-5" />
                </Button>
              </div>
            )}

            {sidebarLayout === "left" && (
              <div className="mt-auto flex w-full flex-col">
                <div
                  className={cn(
                    "flex items-center gap-1 px-4 pb-2",
                    !isOpen && "flex-col px-2",
                  )}
                >
                  {renderDesktopLink(HELP_NAV_ITEM)}
                </div>

                <div className="hover:bg-sidebar-accent mt-2 rounded-lg px-3 py-2 transition-colors hover:rounded-t-md">
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <button
                        type="button"
                        className={cn(
                          "w-full cursor-pointer p-0",
                          !isOpen
                            ? "flex flex-col space-y-2 space-x-0 py-2"
                            : "flex flex-row items-center space-y-0 space-x-3 py-2",
                        )}
                        aria-label="Open profile menu"
                      >
                        <Avatar className="h-10 w-10">
                          {profileImage && (
                            <AvatarImage
                              src={profileImage}
                              alt="Microsoft profile"
                            />
                          )}
                          <AvatarFallback className="bg-sidebar-accent text-sidebar-accent-foreground text-sm font-medium">
                            {getUserInitials(userPermissions?.email)}
                          </AvatarFallback>
                        </Avatar>
                        {userPermissions && isOpen && (
                          <div className="min-w-0 items-start text-left">
                            <span className="text-sidebar-foreground block max-w-full truncate text-sm font-medium">
                              {userPermissions.email}
                            </span>
                            <Badge
                              variant="outline"
                              className={cn(
                                "mt-1.5 h-5 px-2 py-1 text-xs",
                                getPermissionColor(userPermissions.permission),
                              )}
                            >
                              {userPermissions.permission}
                            </Badge>
                          </div>
                        )}
                      </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-64">
                      {userPermissions && (
                        <div className="border-b px-3 py-2">
                          <div className="text-sm font-medium">
                            {userPermissions.email}
                          </div>
                          <div className="mt-1">
                            <Badge
                              variant="outline"
                              className={cn(
                                "px-2 py-0.5 text-xs",
                                getPermissionColor(userPermissions.permission),
                              )}
                            >
                              {userPermissions.permission}
                            </Badge>
                          </div>
                        </div>
                      )}

                      {userMenuEntries.map(renderUserMenuEntry)}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>

                <div className="border-sidebar-border mt-auto border-t p-4">
                  <Button
                    variant="ghost"
                    className={cn(
                      "w-full justify-start p-4 text-red-400 hover:bg-red-900/20 hover:text-red-300",
                      !isOpen && "flex-col space-y-2",
                    )}
                    onClick={handleLogout}
                    aria-label="Logout"
                  >
                    <LogOut className="h-5 w-5" />
                    {isOpen && <span className="ml-3">Logout</span>}
                  </Button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <div
        className={cn(
          "flex-1 transition-all duration-300 ease-in-out",
          isDevelopmentBannerEnabled
            ? "pb-[calc(6rem+env(safe-area-inset-bottom))] md:pb-8"
            : "pb-[calc(4rem+env(safe-area-inset-bottom))] md:pb-0",
          sidebarLayout === "top"
            ? "md:mt-16"
            : isOpen
              ? "md:mt-0 md:ml-64"
              : "md:mt-0 md:ml-16",
        )}
      >
        {children}
      </div>
    </div>
  );
}
