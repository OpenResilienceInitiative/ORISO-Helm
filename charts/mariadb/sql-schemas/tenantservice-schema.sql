DROP SEQUENCE IF EXISTS `sequence_tenant`;
CREATE SEQUENCE `sequence_tenant` start with 1 minvalue 0 maxvalue 9223372036854775806 increment by 1 nocache nocycle ENGINE=InnoDB;
DO SETVAL(`sequence_tenant`, 28, 0);

DROP TABLE IF EXISTS `DATABASECHANGELOG`;
CREATE TABLE `DATABASECHANGELOG` (
 `ID` varchar(255) NOT NULL,
 `AUTHOR` varchar(255) NOT NULL,
 `FILENAME` varchar(255) NOT NULL,
 `DATEEXECUTED` datetime NOT NULL,
 `ORDEREXECUTED` int(11) NOT NULL,
 `EXECTYPE` varchar(10) NOT NULL,
 `MD5SUM` varchar(35) DEFAULT NULL,
 `DESCRIPTION` varchar(255) DEFAULT NULL,
 `COMMENTS` varchar(255) DEFAULT NULL,
 `TAG` varchar(255) DEFAULT NULL,
 `LIQUIBASE` varchar(20) DEFAULT NULL,
 `CONTEXTS` varchar(255) DEFAULT NULL,
 `LABELS` varchar(255) DEFAULT NULL,
 `DEPLOYMENT_ID` varchar(10) DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

DROP TABLE IF EXISTS `DATABASECHANGELOGLOCK`;
CREATE TABLE `DATABASECHANGELOGLOCK` (
 `ID` int(11) NOT NULL,
 `LOCKED` bit(1) NOT NULL,
 `LOCKGRANTED` datetime DEFAULT NULL,
 `LOCKEDBY` varchar(255) DEFAULT NULL,
 PRIMARY KEY (`ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

DROP TABLE IF EXISTS `tenant_dpa_signature`;
DROP TABLE IF EXISTS `tenant_dpa_version`;
DROP TABLE IF EXISTS `tenant`;
CREATE TABLE `tenant` (
 `id` bigint(21) NOT NULL,
 `name` varchar(40) NOT NULL,
 `subdomain` varchar(255) NOT NULL,
 `licensing_allowed_users` int(11) DEFAULT NULL,
 `theming_logo` longtext DEFAULT NULL,
 `theming_favicon` longtext DEFAULT NULL,
 `theming_primary_color` varchar(15) DEFAULT NULL,
 `theming_secondary_color` varchar(15) DEFAULT NULL,
 `content_impressum` longtext DEFAULT NULL,
 `content_claim` varchar(1024) DEFAULT NULL,
 `settings` varchar(4000) DEFAULT NULL,
 `content_privacy` longtext DEFAULT NULL,
 `content_termsandconditions` longtext DEFAULT NULL,
 `create_date` datetime NOT NULL DEFAULT utc_timestamp(),
 `update_date` datetime NOT NULL DEFAULT utc_timestamp(),
 `privacy_activation_date` datetime DEFAULT NULL,
 `termsandconditions_activation_date` datetime DEFAULT NULL,
 `theming_association_logo` longtext DEFAULT NULL,
 `address` varchar(255) DEFAULT NULL,
 `description` text DEFAULT NULL,
 `content_dpa` longtext DEFAULT NULL,
 `dpa_activation_date` datetime DEFAULT NULL,
 PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb3 COLLATE=utf8mb3_unicode_ci;

DROP SEQUENCE IF EXISTS `sequence_tenant_admin_controls`;
CREATE SEQUENCE sequence_tenant_admin_controls
    INCREMENT BY 1
    MINVALUE = 1
NOMAXVALUE
START WITH 1
CACHE 0;

DROP TABLE IF EXISTS `tenant_admin_controls`;
CREATE TABLE tenant_admin_controls (
                                       id BIGINT NOT NULL,
                                       controls LONGTEXT NOT NULL,
                                       update_date DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP),
                                       PRIMARY KEY (id)
);

-- AVV/Legal (TenantService changesets 0016-0020): DPA signature + version history
DROP SEQUENCE IF EXISTS `sequence_tenant_dpa_signature`;
CREATE SEQUENCE `sequence_tenant_dpa_signature` start with 100000 increment by 1;
DO SETVAL(`sequence_tenant_dpa_signature`, 100000, 0);

CREATE TABLE `tenant_dpa_signature` (
 `id` bigint(21) NOT NULL,
 `tenant_id` bigint(21) NOT NULL,
 `dpa_version` datetime DEFAULT NULL,
 `signer_name` varchar(255) DEFAULT NULL,
 `signer_position` varchar(255) DEFAULT NULL,
 `signer_is_member` int(11) DEFAULT NULL,
 `lang` varchar(10) DEFAULT NULL,
 `signature_status` varchar(20) NOT NULL DEFAULT 'PENDING',
 `signed_at` datetime DEFAULT NULL,
 `create_date` datetime NOT NULL,
 `token_hash` varchar(64) DEFAULT NULL,
 `token_expires_at` datetime DEFAULT NULL,
 `signer_email` varchar(255) DEFAULT NULL,
 `signer_organisation` varchar(255) DEFAULT NULL,
 `forwarded_by_user_id` varchar(64) DEFAULT NULL,
 `source` varchar(64) DEFAULT NULL,
 PRIMARY KEY (`id`),
 KEY `idx_tenant_dpa_signature_tenant` (`tenant_id`),
 CONSTRAINT `fk_tenant_dpa_signature_tenant` FOREIGN KEY (`tenant_id`) REFERENCES `tenant` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

DROP SEQUENCE IF EXISTS `sequence_tenant_dpa_version`;
CREATE SEQUENCE `sequence_tenant_dpa_version` start with 100000 increment by 1;
DO SETVAL(`sequence_tenant_dpa_version`, 100000, 0);

CREATE TABLE `tenant_dpa_version` (
 `id` bigint(21) NOT NULL,
 `tenant_id` bigint(21) NOT NULL,
 `content` longtext DEFAULT NULL,
 `activation_date` datetime NOT NULL,
 `create_date` datetime NOT NULL,
 PRIMARY KEY (`id`),
 KEY `idx_tenant_dpa_version_tenant` (`tenant_id`),
 CONSTRAINT `fk_tenant_dpa_version_tenant` FOREIGN KEY (`tenant_id`) REFERENCES `tenant` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;


INSERT INTO `tenant` (`id`, `name`, `subdomain`, `licensing_allowed_users`, `theming_logo`, `theming_favicon`, `theming_primary_color`, `theming_secondary_color`, `content_impressum`, `content_claim`, `settings`, `content_privacy`, `content_termsandconditions`, `create_date`, `update_date`, `privacy_activation_date`, `termsandconditions_activation_date`, `theming_association_logo`) VALUES
                         (1,'caritas-berlin','online-beratung',100000,NULL,NULL,'#000000','#000000','{\"de\":\"<p>Just Testing the Database, updated from the db.</p>\\n<p>testing</p>\"}','{\"de\":\"Lets make this project running.\"}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":true,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":false,\"featureCallsEnabled\":true,\"featureSupervisionEnabled\":true,\"featureSupervisionAnonymousChatsEnabled\":true,\"featureSupervisionOneOnOneChatsEnabled\":true,\"featureAudioCallsEnabled\":true,\"featureAudioCallsAnonymousChatsEnabled\":true,\"featureAudioCallsOneOnOneChatsEnabled\":true,\"featureAudioCallsGroupChatsEnabled\":true,\"featureAudioCallsSupervisionChatsEnabled\":true,\"featureVideoCallsEnabled\":true,\"featureVideoCallsAnonymousChatsEnabled\":true,\"featureVideoCallsOneOnOneChatsEnabled\":true,\"featureVideoCallsGroupChatsEnabled\":true,\"featureVideoCallsSupervisionChatsEnabled\":true,\"featureThreadsEnabled\":true,\"featureThreadsAnonymousChatsEnabled\":true,\"featureThreadsGroupChatsEnabled\":true,\"featureThreadsOneOnOneEnabled\":true,\"featureThreadsSupervisionChatsEnabled\":true,\"featureVoiceMessagesEnabled\":true,\"featureVoiceMessagesAnonymousChatsEnabled\":true,\"featureVoiceMessagesOneOnOneChatsEnabled\":true,\"featureVoiceMessagesGroupChatsEnabled\":true,\"featureVoiceMessagesSupervisionChatsEnabled\":true,\"featureSystemNotificationEmailsEnabled\":true,\"smtp\":{\"enabled\":true,\"host\":\"smtp.titan.email\",\"port\":587,\"secure\":false,\"username\":\"notifications@oriso-dev.site\",\"password\":\"7#7)&Z&jB\\\"ewlo[\",\"from\":\"notifications@oriso-dev.site\",\"emailThemeColor\":\"#ff0707\"},\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":[\"de\",\"en\",\"ru\",\"ti\",\"tr\",\"fr\",\"uk\"],\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"tenantAdminControls\":{\"permissionsPageEnabled\":true,\"allowedPermissionToggles\":{\"anonymousChat\":true,\"calls\":true,\"supervision\":true,\"supervisionAnonymousChats\":true,\"supervisionOneOnOneChats\":true,\"audioCalls\":true,\"audioCallsAnonymousChats\":true,\"audioCallsOneOnOneChats\":true,\"audioCallsGroupChats\":true,\"audioCallsSupervisionChats\":true,\"videoCalls\":true,\"videoCallsAnonymousChats\":true,\"videoCallsOneOnOneChats\":true,\"videoCallsGroupChats\":true,\"videoCallsSupervisionChats\":true,\"threads\":true,\"threadsAnonymousChats\":true,\"threadsOneOnOneChats\":true,\"threadsGroupChats\":true,\"threadsSupervisionChats\":true,\"voiceMessages\":true,\"voiceMessagesAnonymousChats\":true,\"voiceMessagesOneOnOneChats\":true,\"voiceMessagesGroupChats\":true,\"voiceMessagesSupervisionChats\":true}},\"videoCallAllowed\":false}','{\"de\":\"<h2>let&#39;s update it</h2>\\n<h4>let&#39;s update it</h4>\"}','{}','2025-09-06 21:37:00','2026-04-22 08:55:34',NULL,NULL,NULL),
                         (2,'caritas-hamburg','',100000,'','','','','{}','{}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":false,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":true,\"featureCallsEnabled\":true,\"featureSupervisionEnabled\":true,\"featureSupervisionAnonymousChatsEnabled\":true,\"featureSupervisionOneOnOneChatsEnabled\":true,\"featureAudioCallsEnabled\":true,\"featureAudioCallsAnonymousChatsEnabled\":true,\"featureAudioCallsOneOnOneChatsEnabled\":true,\"featureAudioCallsGroupChatsEnabled\":false,\"featureAudioCallsSupervisionChatsEnabled\":true,\"featureVideoCallsEnabled\":true,\"featureVideoCallsAnonymousChatsEnabled\":true,\"featureVideoCallsOneOnOneChatsEnabled\":true,\"featureVideoCallsGroupChatsEnabled\":false,\"featureVideoCallsSupervisionChatsEnabled\":true,\"featureThreadsEnabled\":true,\"featureThreadsAnonymousChatsEnabled\":true,\"featureThreadsGroupChatsEnabled\":true,\"featureThreadsOneOnOneEnabled\":true,\"featureThreadsSupervisionChatsEnabled\":true,\"featureVoiceMessagesEnabled\":true,\"featureVoiceMessagesAnonymousChatsEnabled\":true,\"featureVoiceMessagesOneOnOneChatsEnabled\":true,\"featureVoiceMessagesGroupChatsEnabled\":true,\"featureVoiceMessagesSupervisionChatsEnabled\":true,\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureSystemNotificationEmailsEnabled\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":[\"en\",\"ru\"],\"smtp\":null,\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"videoCallAllowed\":false}','{}','{}','2026-03-03 04:28:48','2026-03-03 09:35:36',NULL,NULL,''),
                         (3,'caritas-muenchen','caritas-muenchen',100000,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2026-03-03 05:36:26','2026-03-03 05:36:26',NULL,NULL,NULL),
                         (4,'caritas-frankfurt','',100000,'','','','','{}','{}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":false,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":true,\"featureCallsEnabled\":true,\"featureSupervisionEnabled\":true,\"featureSupervisionAnonymousChatsEnabled\":false,\"featureSupervisionOneOnOneChatsEnabled\":false,\"featureAudioCallsEnabled\":true,\"featureAudioCallsAnonymousChatsEnabled\":false,\"featureAudioCallsOneOnOneChatsEnabled\":false,\"featureAudioCallsGroupChatsEnabled\":true,\"featureAudioCallsSupervisionChatsEnabled\":false,\"featureVideoCallsEnabled\":false,\"featureVideoCallsAnonymousChatsEnabled\":false,\"featureVideoCallsOneOnOneChatsEnabled\":false,\"featureVideoCallsGroupChatsEnabled\":false,\"featureVideoCallsSupervisionChatsEnabled\":false,\"featureThreadsEnabled\":true,\"featureThreadsAnonymousChatsEnabled\":false,\"featureThreadsGroupChatsEnabled\":false,\"featureThreadsOneOnOneEnabled\":true,\"featureThreadsSupervisionChatsEnabled\":false,\"featureVoiceMessagesEnabled\":true,\"featureVoiceMessagesAnonymousChatsEnabled\":false,\"featureVoiceMessagesOneOnOneChatsEnabled\":true,\"featureVoiceMessagesGroupChatsEnabled\":false,\"featureVoiceMessagesSupervisionChatsEnabled\":false,\"featureSystemNotificationEmailsEnabled\":false,\"smtp\":null,\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":[\"de\"],\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"tenantAdminControls\":{\"permissionsPageEnabled\":true,\"allowedPermissionToggles\":{\"anonymousChat\":true,\"calls\":true,\"supervision\":true,\"supervisionAnonymousChats\":false,\"supervisionOneOnOneChats\":false,\"audioCalls\":true,\"audioCallsAnonymousChats\":false,\"audioCallsOneOnOneChats\":false,\"audioCallsGroupChats\":true,\"audioCallsSupervisionChats\":false,\"videoCalls\":false,\"videoCallsAnonymousChats\":false,\"videoCallsOneOnOneChats\":false,\"videoCallsGroupChats\":false,\"videoCallsSupervisionChats\":false,\"threads\":true,\"threadsAnonymousChats\":false,\"threadsOneOnOneChats\":true,\"threadsGroupChats\":false,\"threadsSupervisionChats\":false,\"voiceMessages\":true,\"voiceMessagesAnonymousChats\":false,\"voiceMessagesOneOnOneChats\":true,\"voiceMessagesGroupChats\":false,\"voiceMessagesSupervisionChats\":false}},\"videoCallAllowed\":false}','{}','{}','2026-03-07 06:44:43','2026-03-19 13:44:22',NULL,NULL,''),
                         (20,'Caritas Kiel','',10000,NULL,NULL,NULL,NULL,'{}','{}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":false,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":false,\"featureCallsEnabled\":false,\"featureSupervisionEnabled\":false,\"featureSupervisionAnonymousChatsEnabled\":false,\"featureSupervisionOneOnOneChatsEnabled\":false,\"featureAudioCallsEnabled\":false,\"featureAudioCallsAnonymousChatsEnabled\":false,\"featureAudioCallsOneOnOneChatsEnabled\":false,\"featureAudioCallsGroupChatsEnabled\":false,\"featureAudioCallsSupervisionChatsEnabled\":false,\"featureVideoCallsEnabled\":false,\"featureVideoCallsAnonymousChatsEnabled\":false,\"featureVideoCallsOneOnOneChatsEnabled\":false,\"featureVideoCallsGroupChatsEnabled\":false,\"featureVideoCallsSupervisionChatsEnabled\":false,\"featureThreadsEnabled\":false,\"featureThreadsAnonymousChatsEnabled\":false,\"featureThreadsGroupChatsEnabled\":false,\"featureThreadsOneOnOneEnabled\":false,\"featureThreadsSupervisionChatsEnabled\":false,\"featureVoiceMessagesEnabled\":false,\"featureVoiceMessagesAnonymousChatsEnabled\":false,\"featureVoiceMessagesOneOnOneChatsEnabled\":false,\"featureVoiceMessagesGroupChatsEnabled\":false,\"featureVoiceMessagesSupervisionChatsEnabled\":false,\"featureSystemNotificationEmailsEnabled\":false,\"smtp\":null,\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":null,\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"tenantAdminControls\":null,\"videoCallAllowed\":false}','{}','{}','2026-03-30 12:02:53','2026-03-30 12:02:53',NULL,NULL,NULL),
                         (21,'Caritas Wismar','',1000000,'','','','','{}','{\"de\":\"Super Slogan für Super Leute\"}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":false,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":false,\"featureCallsEnabled\":true,\"featureSupervisionEnabled\":true,\"featureSupervisionAnonymousChatsEnabled\":true,\"featureSupervisionOneOnOneChatsEnabled\":false,\"featureAudioCallsEnabled\":true,\"featureAudioCallsAnonymousChatsEnabled\":false,\"featureAudioCallsOneOnOneChatsEnabled\":true,\"featureAudioCallsGroupChatsEnabled\":false,\"featureAudioCallsSupervisionChatsEnabled\":false,\"featureVideoCallsEnabled\":false,\"featureVideoCallsAnonymousChatsEnabled\":false,\"featureVideoCallsOneOnOneChatsEnabled\":false,\"featureVideoCallsGroupChatsEnabled\":false,\"featureVideoCallsSupervisionChatsEnabled\":false,\"featureThreadsEnabled\":false,\"featureThreadsAnonymousChatsEnabled\":false,\"featureThreadsGroupChatsEnabled\":false,\"featureThreadsOneOnOneEnabled\":false,\"featureThreadsSupervisionChatsEnabled\":false,\"featureVoiceMessagesEnabled\":false,\"featureVoiceMessagesAnonymousChatsEnabled\":false,\"featureVoiceMessagesOneOnOneChatsEnabled\":false,\"featureVoiceMessagesGroupChatsEnabled\":false,\"featureVoiceMessagesSupervisionChatsEnabled\":false,\"featureSystemNotificationEmailsEnabled\":false,\"smtp\":null,\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":[\"de\"],\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"tenantAdminControls\":null,\"videoCallAllowed\":false}','{}','{}','2026-03-31 13:10:11','2026-03-31 13:23:07',NULL,NULL,''),
                         (22,'Caritas Augsburg','',5000,'','','','','{}','{}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":false,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":false,\"featureCallsEnabled\":false,\"featureSupervisionEnabled\":false,\"featureSupervisionAnonymousChatsEnabled\":false,\"featureSupervisionOneOnOneChatsEnabled\":false,\"featureAudioCallsEnabled\":false,\"featureAudioCallsAnonymousChatsEnabled\":false,\"featureAudioCallsOneOnOneChatsEnabled\":false,\"featureAudioCallsGroupChatsEnabled\":false,\"featureAudioCallsSupervisionChatsEnabled\":false,\"featureVideoCallsEnabled\":false,\"featureVideoCallsAnonymousChatsEnabled\":false,\"featureVideoCallsOneOnOneChatsEnabled\":false,\"featureVideoCallsGroupChatsEnabled\":false,\"featureVideoCallsSupervisionChatsEnabled\":false,\"featureThreadsEnabled\":false,\"featureThreadsAnonymousChatsEnabled\":false,\"featureThreadsGroupChatsEnabled\":false,\"featureThreadsOneOnOneEnabled\":false,\"featureThreadsSupervisionChatsEnabled\":false,\"featureVoiceMessagesEnabled\":false,\"featureVoiceMessagesAnonymousChatsEnabled\":false,\"featureVoiceMessagesOneOnOneChatsEnabled\":false,\"featureVoiceMessagesGroupChatsEnabled\":false,\"featureVoiceMessagesSupervisionChatsEnabled\":false,\"featureSystemNotificationEmailsEnabled\":false,\"smtp\":null,\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":[\"de\"],\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"tenantAdminControls\":null,\"videoCallAllowed\":false}','{}','{}','2026-04-14 06:48:47','2026-04-14 07:19:31',NULL,NULL,''),
                         (23,'14. Träger','',1000,NULL,NULL,NULL,NULL,'{}','{}','{\"featureStatisticsEnabled\":false,\"featureTopicsEnabled\":true,\"topicsInRegistrationEnabled\":true,\"featureDemographicsEnabled\":false,\"featureAppointmentsEnabled\":false,\"featureGroupChatV2Enabled\":false,\"featureToolsEnabled\":false,\"featureAnonymousChatEnabled\":false,\"featureCallsEnabled\":false,\"featureSupervisionEnabled\":false,\"featureSupervisionAnonymousChatsEnabled\":false,\"featureSupervisionOneOnOneChatsEnabled\":false,\"featureAudioCallsEnabled\":false,\"featureAudioCallsAnonymousChatsEnabled\":false,\"featureAudioCallsOneOnOneChatsEnabled\":false,\"featureAudioCallsGroupChatsEnabled\":false,\"featureAudioCallsSupervisionChatsEnabled\":false,\"featureVideoCallsEnabled\":false,\"featureVideoCallsAnonymousChatsEnabled\":false,\"featureVideoCallsOneOnOneChatsEnabled\":false,\"featureVideoCallsGroupChatsEnabled\":false,\"featureVideoCallsSupervisionChatsEnabled\":false,\"featureThreadsEnabled\":false,\"featureThreadsAnonymousChatsEnabled\":false,\"featureThreadsGroupChatsEnabled\":false,\"featureThreadsOneOnOneEnabled\":false,\"featureThreadsSupervisionChatsEnabled\":false,\"featureVoiceMessagesEnabled\":false,\"featureVoiceMessagesAnonymousChatsEnabled\":false,\"featureVoiceMessagesOneOnOneChatsEnabled\":false,\"featureVoiceMessagesGroupChatsEnabled\":false,\"featureVoiceMessagesSupervisionChatsEnabled\":false,\"featureSystemNotificationEmailsEnabled\":false,\"smtp\":null,\"featureAttachmentUploadDisabled\":false,\"showAskerProfile\":false,\"featureToolsOIDCToken\":null,\"activeLanguages\":null,\"featureCentralDataProtectionEnabled\":false,\"featureCentralDataProtectionTemplateEnabled\":false,\"tenantAdminControls\":null,\"videoCallAllowed\":false}','{}','{}','2026-04-14 07:21:07','2026-04-14 07:21:07',NULL,NULL,NULL);


UPDATE tenantservice.tenant
SET content_impressum='{"de":"..."}', content_privacy='{"de":"..."}', content_termsandconditions='{"de":"..."}'
WHERE id=1;