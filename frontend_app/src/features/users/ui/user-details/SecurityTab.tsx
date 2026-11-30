import { useState } from "react";
import { Key, Shield } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { BusinessUnitAssignment } from "./BusinessUnitAssignment";
import type { User } from "@/features/users/data/api";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  changeUserPassword,
  resetEditorUsageAgreement,
  updateUserPermission,
} from "@/features/users/data/api";
import { usersKeys } from "@/features/users/data/keys";
import { formatDate } from "@/lib/date-utils";
import { PermissionLevel, hasPermissionLevel } from "@/types/permissions";

interface SecurityTabProps {
  user: User;
}

export function SecurityTab({ user }: SecurityTabProps) {
  const queryClient = useQueryClient();
  const [permission, setPermission] = useState<PermissionLevel>(user.permission);
  const [password, setPassword] = useState("");
  
  const permissionMutation = useMutation({
    mutationFn: (newPermission: PermissionLevel) => updateUserPermission(user.id, newPermission),
    onSuccess: () => {
      toast.success(`Permission updated to ${permission}`);
      queryClient.invalidateQueries({ queryKey: usersKeys.user(user.id) });
    },
    onError: (error: Error) => {
      toast.error(`Failed to update permission: ${error.message}`);
      setPermission(user.permission); // Reset on error
    },
  });

  const agreementMutation = useMutation({
    mutationFn: () => resetEditorUsageAgreement(user.id),
    onSuccess: async (agreement) => {
      queryClient.setQueryData(usersKeys.user(user.id), {
        ...user,
        ...agreement,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: usersKeys.root() }),
        queryClient.invalidateQueries({ queryKey: usersKeys.all() }),
      ]);
      toast.success("Editor Usage Agreement reset. The user will be asked to accept it again.");
    },
    onError: (error: Error) => {
      toast.error(`Failed to reset Editor Usage Agreement: ${error.message}`);
    },
  });

  const passwordMutation = useMutation({
    mutationFn: (newPassword: string) => changeUserPassword(user.id, newPassword),
    onSuccess: () => {
      toast.success("Password changed successfully");
      setPassword("");
    },
    onError: (error: Error) => {
      toast.error(`Failed to change password: ${error.message}`);
    },
  });

  const handlePermissionChange = () => {
    if (permission !== user.permission) {
      permissionMutation.mutate(permission);
    }
  };

  const handlePasswordChange = (e: React.FormEvent) => {
    e.preventDefault();
    if (password.trim()) {
      passwordMutation.mutate(password);
    }
  };

  const agreementAccepted = user.editor_usage_agreement_accepted === true;
  const agreementRequired = hasPermissionLevel(
    user.permission,
    PermissionLevel.EDITOR,
  );

  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="space-y-4">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Shield className="h-5 w-5" />
              Role & Permissions
            </CardTitle>
            <CardDescription>
              Control the user's access level within the application.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="role">Role</Label>
              <div className="flex flex-col sm:flex-row gap-2">
                <Select 
                  value={permission} 
                  onValueChange={(val) => setPermission(val as PermissionLevel)}
                >
                  <SelectTrigger id="role" className="w-full">
                    <SelectValue placeholder="Select role" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={PermissionLevel.ADMIN}>Admin</SelectItem>
                    <SelectItem value={PermissionLevel.EDITOR}>Editor</SelectItem>
                    <SelectItem value={PermissionLevel.USER}>User</SelectItem>
                  </SelectContent>
                </Select>
                <Button 
                  onClick={handlePermissionChange}
                  disabled={permission === user.permission || permissionMutation.isPending}
                  className="w-full sm:w-auto"
                >
                  {permissionMutation.isPending ? "Saving..." : "Save"}
                </Button>
              </div>
            </div>
            <div className="text-sm text-muted-foreground space-y-1">
              <p><strong>Admin:</strong> Full access to all resources and settings.</p>
              <p><strong>Editor:</strong> Can manage content within assigned business units.</p>
              <p><strong>User:</strong> Read-only access to assigned content.</p>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Editor Usage Agreement</CardTitle>
            <CardDescription>
              Reset the user's acknowledgment so they must accept the agreement
              again.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-col gap-2">
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium">Status:</span>
                <Badge
                  variant="outline"
                  className={
                    agreementAccepted
                      ? "border-green-300 bg-green-50 text-green-800 dark:border-green-800 dark:bg-green-950/40 dark:text-green-200"
                      : agreementRequired
                        ? "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
                        : "text-muted-foreground"
                  }
                >
                  {agreementAccepted
                    ? "Accepted"
                    : agreementRequired
                      ? "Not accepted"
                      : "Not required"}
                </Badge>
              </div>
              {agreementAccepted && user.editor_usage_agreement_accepted_at ? (
                <span className="text-sm text-muted-foreground">
                  Accepted on {formatDate(user.editor_usage_agreement_accepted_at)}
                </span>
              ) : null}
            </div>
            <Button
              type="button"
              variant="outline"
              disabled={!agreementAccepted || agreementMutation.isPending}
              onClick={() => agreementMutation.mutate()}
            >
              {agreementMutation.isPending
                ? "Resetting..."
                : "Reset agreement"}
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Key className="h-5 w-5" />
              Change Password
            </CardTitle>
            <CardDescription>
              Update the user's password.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handlePasswordChange} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="password">New Password</Label>
                <Input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter new password"
                  minLength={8}
                />
              </div>
              <Button 
                type="submit" 
                disabled={!password.trim() || passwordMutation.isPending}
                className="w-full sm:w-auto"
              >
                {passwordMutation.isPending ? "Updating..." : "Update Password"}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>

      <div className="space-y-4">
        <BusinessUnitAssignment user={user} />
      </div>
    </div>
  );
}


