//  @ts-check

import { tanstackConfig } from "@tanstack/eslint-config";
import { readdirSync } from "node:fs";
import queryPlugin from "@tanstack/eslint-plugin-query";

const FEATURE_NAMES = readdirSync(new URL("./src/features/", import.meta.url), {
	withFileTypes: true,
}).filter((entry) => entry.isDirectory()).map((entry) => entry.name);

const FEATURE_TEST_IGNORES = [
	"**/*.test.ts",
	"**/*.test.tsx",
	"**/*.spec.ts",
	"**/*.spec.tsx",
	"**/__tests__/**",
];

function escapeForRegex(value) {
	return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function createFeatureBoundaryRule(featureName, severity, patterns) {
	const escapedFeatureName = escapeForRegex(featureName);

	return {
		files: [`src/features/${featureName}/**/*.{ts,tsx}`],
		ignores: FEATURE_TEST_IGNORES,
		rules: {
			"no-restricted-imports": [
				severity,
				{
					patterns: patterns.map((pattern) => ({
						regex: pattern(escapedFeatureName),
						message:
							"Cross-feature internals are restricted. Prefer public feature APIs (for example '@/features/<feature>' or '@/features/<feature>/<layer>').",
					})),
				},
			],
		},
	};
}

const featureBoundaryCriticalRules = FEATURE_NAMES.map((featureName) =>
	createFeatureBoundaryRule(featureName, "error", [
		// Critical no-go: state context files are implementation details, not cross-feature contracts.
		(currentFeature) =>
			`^@/features/(?!${currentFeature}(?:/|$))[^/]+/state/context(?:\\?.*)?$`,
		// Critical no-go: deeply nested UI hooks are unstable internal paths.
		(currentFeature) =>
			`^@/features/(?!${currentFeature}(?:/|$))[^/]+/ui/.+/hooks/.+`,
	])
);

const renameViews = [
	"src/features/recordings/ui/RecordingNameEditor.tsx",
	"src/features/recordings/ui/AudioRecordingCard.tsx",
	"src/features/recordings/ui/RecordingDetails/RecordingHeader.tsx",
];
const recordingViews = [
	...renameViews,
	"src/features/recordings/ui/JobDeleteDialog.tsx",
	"src/features/recordings/ui/JobShareDialog.tsx",
	"src/features/recordings/ui/JobSharingInfo.tsx",
	"src/features/recordings/ui/ReprocessAnalysisDialog.tsx",
	"src/features/recordings/ui/SharedJobsPage.tsx",
	"src/features/admin/ui/all-jobs-page.tsx",
	"src/features/admin/ui/deleted-jobs-page.tsx",
];
const cacheOwnerRestriction = {
	name: "@tanstack/react-query",
	importNames: ["useMutation", "useQueryClient", "QueryClient"],
	message: "Use a feature command; cache ownership belongs in its data layer.",
};
const transportConstructionRestriction = {
	selector: "ImportDeclaration[source.value='axios'] > ImportDefaultSpecifier, ImportDeclaration[source.value='axios'] > ImportNamespaceSpecifier, ImportDeclaration[source.value='axios'] > ImportSpecifier[imported.name=/^(default|create|Axios)$/]",
	message: "Construct authenticated clients only in the shared transport adapters.",
};

// Other private imports are checked against the resolved architecture baseline.
// Any later scoped no-restricted-imports rule must retain these patterns:
// flat configuration replaces the whole rule. Migrated recording views compose them below.

export default [
	{
		ignores: [
			"dist/**",
			".cache/**",
			"coverage/**",
			"htmlcov/**",
			"playwright-report/**",
			"test-results/**",
			"public/auth-config.js",
			"eslint.config.js",
			"prettier.config.js",
			"tailwind.config.js",
			"vite.config.js",
			"src/env.d.ts",
		],
	},
	...tanstackConfig,
	...featureBoundaryCriticalRules,
	{
		files: ["src/shared/session/policy.ts", "src/shared/session/lib/auth-token.ts", "src/shared/session/lib/auth-storage.ts", "src/shared/api/client/interceptors/authInterceptor.ts", "src/shared/api/client/fetchClient.ts", "src/shared/api/client/destination.ts", "src/app/providers/auth.tsx"],
		ignores: FEATURE_TEST_IGNORES,
		rules: {
			"@typescript-eslint/no-floating-promises": ["error", { ignoreVoid: false }],
			"@typescript-eslint/no-misused-promises": "error",
			"@typescript-eslint/no-unsafe-assignment": "error",
			"@typescript-eslint/no-unsafe-argument": "error",
			"@typescript-eslint/no-unsafe-call": "error",
			"@typescript-eslint/no-unsafe-member-access": "error",
			"@typescript-eslint/no-unsafe-return": "error",
		},
	},
	{
		files: ["src/**/*.{ts,tsx}"],
		ignores: [...FEATURE_TEST_IGNORES, "src/shared/api/client/**"],
		rules: {
			// Default, namespace and named construction imports all bypass the approved clients.
			// Syntax restrictions compose with each layer's no-restricted-imports rule.
			"no-restricted-syntax": ["error", transportConstructionRestriction],
		},
	},
	{
		files: ["src/components/ui/**/*.{ts,tsx}"],
		ignores: FEATURE_TEST_IGNORES,
		rules: { "no-restricted-imports": ["error", { paths: [cacheOwnerRestriction] }] },
	},
	...recordingViews.map((file) => ({
		files: [file],
		rules: {
			"no-restricted-imports": ["error", {
				paths: [cacheOwnerRestriction],
				patterns: [...featureBoundaryCriticalRules[FEATURE_NAMES.indexOf(file.split("/")[2])].rules["no-restricted-imports"][1].patterns, {
					regex: "(?:(?:^|/)data/|^\\.\\.?/)(?:api|keys|cache)(?:\\.[jt]sx?)?$",
					message: "Consume a recording command or query interface, not transport or cache representation.",
				}],
			}],
			"no-restricted-syntax": ["error", transportConstructionRestriction, {
				selector: "Property[key.name='queryKey'] > ArrayExpression, Property[key.value='queryKey'] > ArrayExpression",
				message: "Query keys are constructed in the recording query module.",
			}, {
				selector: "CallExpression[callee.object.name='localStorage'][callee.property.name=/^(setItem|removeItem|clear)$/], CallExpression[callee.object.property.name='localStorage'][callee.property.name=/^(setItem|removeItem|clear)$/]",
				message: "Keep recording persistence in its data modules; do not maintain a second cache in a view.",
			}],
		},
	})),
	{
		files: ["src/workflows/**/*.{ts,tsx}"],
		ignores: FEATURE_TEST_IGNORES,
		rules: {
			"no-restricted-imports": ["error", { paths: [cacheOwnerRestriction] }],
			"no-restricted-syntax": ["error", transportConstructionRestriction, {
				selector: "CallExpression[callee.name='fetch'], CallExpression[callee.object.name='window'][callee.property.name='fetch'], NewExpression[callee.name='XMLHttpRequest']",
				message: "Use feature capabilities; transport belongs to their data adapters.",
			}, {
				selector: "MemberExpression[object.name=/^(localStorage|sessionStorage)$/], MemberExpression[object.object.name='window'][object.property.name=/^(localStorage|sessionStorage)$/]",
				message: "Use designated storage interfaces; persistence belongs to its owning capability.",
			}],
		},
	},
	{
		files: ["src/features/recordings/data/commands/**/*.ts", "src/features/recordings/data/cache.ts", "src/features/recordings/data/keys.ts", "src/features/users/data/hooks.ts", "src/features/users/data/queries.ts", "src/components/ui/editable-display-name.tsx", ...renameViews],
		ignores: FEATURE_TEST_IGNORES,
		rules: {
			"@typescript-eslint/no-floating-promises": ["error", { ignoreVoid: false }],
			"@typescript-eslint/no-misused-promises": "error",
			"@typescript-eslint/no-unsafe-assignment": "error",
			"@typescript-eslint/no-unsafe-argument": "error",
			"@typescript-eslint/no-unsafe-call": "error",
			"@typescript-eslint/no-unsafe-member-access": "error",
			"@typescript-eslint/no-unsafe-return": "error",
		},
	},
	{
		files: ["src/features/recordings/data/**/*.{ts,tsx}", "src/features/users/data/hooks.ts", "src/features/users/data/queries.ts", ...recordingViews],
		ignores: FEATURE_TEST_IGNORES,
		plugins: { "@tanstack/query": queryPlugin },
		rules: {
			"@tanstack/query/exhaustive-deps": "error",
			"@tanstack/query/stable-query-client": "error",
			"@tanstack/query/no-unstable-deps": "error",
		},
	},
];
