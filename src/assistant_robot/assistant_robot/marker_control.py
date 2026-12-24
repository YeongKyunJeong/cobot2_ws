"""No hardware backend until grasp and return poses have been validated."""


class MarkerControl:
    held_object_id = ''
    gripper_state = 'UNKNOWN'

    def pick(self):
        raise NotImplementedError('RG2 hardware disabled')

    def release(self):
        raise NotImplementedError('RG2 hardware disabled')
