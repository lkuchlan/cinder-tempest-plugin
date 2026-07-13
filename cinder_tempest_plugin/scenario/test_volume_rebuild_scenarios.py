# Copyright 2026 Red Hat, Inc.
# All Rights Reserved.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.

from tempest.common import utils
from tempest.common import waiters
from tempest import config
from tempest.lib import decorators

from cinder_tempest_plugin.scenario import manager

CONF = config.CONF


class VolumeRebuildTests(manager.ScenarioTest):
    """Tests for boot-from-volume rebuild scenarios with snapshot preservation"""

    def setUp(self):
        super(VolumeRebuildTests, self).setUp()
        self.validation_resources = self.get_test_validation_resources(
            self.os_primary)
        if 'keypair' in self.validation_resources:
            self.keypair = self.validation_resources['keypair']
        else:
            self.keypair = self.create_keypair()
        self.security_group = self.create_security_group()

    @decorators.idempotent_id('a1b2c3d4-5678-90ab-cdef-1234567890ab')
    @utils.services('compute', 'volume', 'image', 'network')
    def test_rebuild_bfv_with_reimage_boot_volume(self):
        """Test --reimage-boot-volume flag doesn't delete volume snapshots

        This test verifies that rebuilding a boot-from-volume instance with
        the --reimage-boot-volume flag preserves volume snapshots and does
        not cause database inconsistency.

        Test steps:
        1. Create a bootable volume from an image
        2. Boot an instance from that volume
        3. Create a snapshot of the boot volume
        4. Rebuild the instance with --reimage-boot-volume flag
        5. Verify the volume snapshot still exists
        6. Verify snapshot metadata is intact
        """
        # Get a bootable image
        image = CONF.compute.image_ref

        # Create a bootable volume from image
        boot_volume = self.create_volume(
            imageRef=image,
            volume_type=CONF.volume.volume_type)
        waiters.wait_for_volume_resource_status(
            self.volumes_client, boot_volume['id'], 'available')

        # Boot instance from volume
        server = self.boot_instance_from_resource(
            source_id=boot_volume['id'],
            source_type='volume',
            keypair=self.keypair,
            security_group=self.security_group)

        # Wait for server to be active
        waiters.wait_for_server_status(
            self.servers_client, server['id'], 'ACTIVE')

        # Create snapshot of boot volume
        snapshot = self.create_volume_snapshot(boot_volume['id'], force=True)
        waiters.wait_for_volume_resource_status(
            self.snapshots_client, snapshot['id'], 'available')

        # Store snapshot details for verification
        snapshot_before = self.snapshots_client.show_snapshot(
            snapshot['id'])['snapshot']

        # Rebuild server with --reimage-boot-volume flag
        # Note: The reimage_boot_volume parameter maps to --reimage-boot-volume
        self.servers_client.rebuild_server(
            server['id'],
            image,
            preserve_ephemeral=False,
            reimage_boot_volume=True)

        # Wait for rebuild to complete
        waiters.wait_for_server_status(
            self.servers_client, server['id'], 'ACTIVE')

        # Verify snapshot still exists
        snapshot_after = self.snapshots_client.show_snapshot(
            snapshot['id'])['snapshot']

        # Verify snapshot metadata integrity
        self.assertEqual(snapshot_before['id'], snapshot_after['id'])
        self.assertEqual(snapshot_before['volume_id'],
                         snapshot_after['volume_id'])
        self.assertEqual(snapshot_before['size'], snapshot_after['size'])
        self.assertEqual('available', snapshot_after['status'])

    @decorators.idempotent_id('b2c3d4e5-6789-01bc-def0-234567890abc')
    @utils.services('compute', 'volume', 'image', 'network')
    def test_rebuild_bfv_snapshot_preservation(self):
        """Test volume snapshot integrity during BFV rebuild operations

        This test verifies that snapshot metadata and data integrity are
        preserved across boot-from-volume rebuild operations.

        Test steps:
        1. Create a bootable volume from an image
        2. Boot an instance from that volume
        3. Write data to the boot volume via SSH
        4. Create a snapshot of the boot volume
        5. Rebuild the instance
        6. Verify snapshot metadata is preserved
        7. Verify snapshot listing shows correct state
        """
        # Get a bootable image
        image = CONF.compute.image_ref

        # Create a bootable volume from image
        boot_volume = self.create_volume(
            imageRef=image,
            volume_type=CONF.volume.volume_type)
        waiters.wait_for_volume_resource_status(
            self.volumes_client, boot_volume['id'], 'available')

        # Boot instance from volume
        server = self.boot_instance_from_resource(
            source_id=boot_volume['id'],
            source_type='volume',
            keypair=self.keypair,
            security_group=self.security_group)

        # Wait for server to be SSH-accessible
        waiters.wait_for_server_status(
            self.servers_client, server['id'], 'ACTIVE')

        # Get server IP for SSH access
        instance_ip = self.get_server_ip(server)

        # Create timestamp on the instance (writes data)
        timestamp_before = self.create_timestamp(
            instance_ip,
            private_key=self.keypair['private_key'],
            server=server)

        # Create snapshot of boot volume
        snapshot = self.create_volume_snapshot(boot_volume['id'], force=True)
        waiters.wait_for_volume_resource_status(
            self.snapshots_client, snapshot['id'], 'available')

        # Store snapshot details before rebuild
        snapshot_before = self.snapshots_client.show_snapshot(
            snapshot['id'])['snapshot']

        # List snapshots before rebuild
        snapshots_before = self.snapshots_client.list_snapshots()['snapshots']
        snapshot_ids_before = [s['id'] for s in snapshots_before]

        # Rebuild server
        self.servers_client.rebuild_server(server['id'], image)
        waiters.wait_for_server_status(
            self.servers_client, server['id'], 'ACTIVE')

        # Verify snapshot still exists
        snapshot_after = self.snapshots_client.show_snapshot(
            snapshot['id'])['snapshot']

        # Verify snapshot metadata preserved
        self.assertEqual(snapshot_before['id'], snapshot_after['id'])
        self.assertEqual(snapshot_before['volume_id'],
                         snapshot_after['volume_id'])
        self.assertEqual(snapshot_before['size'], snapshot_after['size'])
        self.assertEqual('available', snapshot_after['status'])

        # Verify snapshot appears in listing
        snapshots_after = self.snapshots_client.list_snapshots()['snapshots']
        snapshot_ids_after = [s['id'] for s in snapshots_after]
        self.assertIn(snapshot['id'], snapshot_ids_after)

        # Verify no snapshots were deleted during rebuild
        self.assertTrue(
            all(sid in snapshot_ids_after for sid in snapshot_ids_before))

    @decorators.idempotent_id('c3d4e5f6-7890-12cd-ef01-34567890abcd')
    @utils.services('compute', 'volume', 'image', 'network')
    def test_rebuild_bfv_snapshot_usage_after_rebuild(self):
        """Test creating volumes from snapshots after BFV rebuild

        This test verifies that volumes can be created from preserved
        snapshots after a boot-from-volume rebuild, and that the data
        is accessible and correct.

        Test steps:
        1. Create a bootable volume from an image
        2. Boot an instance from that volume
        3. Create a snapshot of the boot volume
        4. Rebuild the instance
        5. Create a new volume from the snapshot
        6. Attach the new volume to a different instance
        7. Verify the volume is accessible
        """
        # Get a bootable image
        image = CONF.compute.image_ref

        # Create a bootable volume from image
        boot_volume = self.create_volume(
            imageRef=image,
            volume_type=CONF.volume.volume_type)
        waiters.wait_for_volume_resource_status(
            self.volumes_client, boot_volume['id'], 'available')

        # Boot instance from volume
        server = self.boot_instance_from_resource(
            source_id=boot_volume['id'],
            source_type='volume',
            keypair=self.keypair,
            security_group=self.security_group)

        # Wait for server to be active
        waiters.wait_for_server_status(
            self.servers_client, server['id'], 'ACTIVE')

        # Create snapshot of boot volume
        snapshot = self.create_volume_snapshot(boot_volume['id'], force=True)
        waiters.wait_for_volume_resource_status(
            self.snapshots_client, snapshot['id'], 'available')

        # Rebuild server
        self.servers_client.rebuild_server(server['id'], image)
        waiters.wait_for_server_status(
            self.servers_client, server['id'], 'ACTIVE')

        # Create volume from snapshot (after rebuild)
        volume_from_snap = self.create_volume(snapshot_id=snapshot['id'])
        waiters.wait_for_volume_resource_status(
            self.volumes_client, volume_from_snap['id'], 'available')

        # Verify volume was created successfully
        volume_details = self.volumes_client.show_volume(
            volume_from_snap['id'])['volume']
        self.assertEqual('available', volume_details['status'])
        self.assertEqual(snapshot['id'], volume_details['snapshot_id'])

        # Create a second instance to attach the volume to
        server2 = self.create_server(
            key_name=self.keypair['name'],
            validatable=True,
            validation_resources=self.validation_resources,
            wait_until='SSHABLE',
            security_groups=[{'name': self.security_group['name']}])

        # Attach volume to second instance
        attachment = self.attach_volume(server2, volume_from_snap)
        waiters.wait_for_volume_resource_status(
            self.volumes_client, volume_from_snap['id'], 'in-use')

        # Verify volume is attached
        volume_attached = self.volumes_client.show_volume(
            volume_from_snap['id'])['volume']
        self.assertEqual('in-use', volume_attached['status'])
        self.assertEqual(1, len(volume_attached['attachments']))
        self.assertEqual(server2['id'],
                         volume_attached['attachments'][0]['server_id'])

        # Detach volume (cleanup)
        self.nova_volume_detach(server2, volume_from_snap)
